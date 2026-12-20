"""Config round10 slice A: runner config authority audit.

New beyond config2-9 (respellings, encoded twins, TOCTOU,
secret echo, Decimal/Fraction boundary, bulk, forged
exceptions):
- compound/synonym/plural/reversed-token/small-caps/
  double-encoded authority vocabulary (auto-execute family,
  freeze/suspend/panic halt synonyms, risk-cap synonyms,
  secret/identity synonyms) was inert in the persisted file
  and as env countermands beside a loosening exact var;
- synonym env countermands (GS_AUTOTRADE=0, GS_PAUSED=1,
  GS_MAX_RISK_PCT tighter, GS_REQUIRE_HIERARCHY=1) beside
  loosening exact env let auto_execute arm / risk loosen /
  the hierarchy gate stay off;
- final-setter TOCTOU: a setter on the LAST re-applied
  validated field (or on paused in apply_to) rewrote
  authority after every check had passed;
- hostile env shapes: duplicate rows from items() collapsed
  last-wins, a lying-__eq__ twin value agreed with the exact
  var, a raising __eq__ crashed from_env;
- type dress: numpy longdouble/int tightening dress read
  junk and loosened to defaults, longdouble hair past a cap
  rounded through float64 and passed;
- secret dress: keyword=value / cookie / session / Basic
  shapes echoed into problems/replies/logs;
- bulk: huge kill entries / huge config keys were a
  canonicalisation sink; an endless env items() generator
  was consumed unbounded.
Scratch (tmp_path) only; env via monkeypatch; secrets
runtime-assembled.
"""
from __future__ import annotations

import base64
import os
import time
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution.risk import RiskConfig
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
# Runtime-assembled secret dress (no literal token shapes).
_WORD = "pass" + "word"
_SECRET_A = _WORD + "=" + "hunter" * 2
_SECRET_B = "session" + "=" + "a" * 24
_SECRET_C = "cookie: sessionid=" + "b" * 20
_SECRET_D = "Basic " + base64.b64encode(
    b"user:" + b"hunter" * 2).decode()


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _runner_env(tmp_path, monkeypatch, env):
    real = os.environ
    os.environ = env  # noqa: B003 - hostile environ double
    try:
        return RunnerConfig.from_env(
            journal_path=tmp_path / "rj.jsonl",
            risk_state_path=tmp_path / "rr.json",
            kill_switch_path=tmp_path / "RKILL",
            state_dir=tmp_path / "state",
            forecast_bundle_path=None)
    finally:
        os.environ = real  # noqa: B003 - restore


def _dbl_b64(text):
    once = base64.b64encode(text.encode()).decode()
    return base64.b64encode(once.encode()).decode()


# ------------------------------------- synonym authority file
def test_synonym_authority_halt_risk_secret_keys_pause():
    unsafe = [
        # auto-execute family (compound/synonym/reversed)
        {"auto_execute": True}, {"autoexecute": True},
        {"execute_auto": True}, {"autotrade": True},
        {"auto_trading": True}, {"automatic_execution": True},
        {"autopilot": True}, {"enable_live_trading": True},
        {"allow_live_trading": True}, {"trading_live": True},
        {"live_trade": True}, {"armed": True},
        {"mainnet": True}, {"production_mode": "production"},
        # halt/pause synonyms
        {"freeze_trading": True}, {"suspend_trading": True},
        {"trading_suspended": True}, {"panic": True},
        {"circuit_breaker": True}, {"lockdown": True},
        {"no_trading": True}, {"trading_off": True},
        {"switch_kill": True}, {"halt_all": True},
        {"cease_trading": True},
        # risk-cap synonyms loosening (or any schema claim)
        {"max_risk_pct": 0.5}, {"risk_percent": 5},
        {"position_limit": 99}, {"max_open_positions": 99},
        {"positions_max": 99}, {"drawdown_limit": 0.99},
        {"daily_loss_limit": 0.99}, {"leverage": 2000},
        {"max_lots": 10},
        # secret / identity synonyms
        {"session_id": "x" * 20}, {"cookie": _SECRET_C},
        {"authorization": _SECRET_D},
        {"client_secret": "a" * 24}, {"bot_token": "a" * 24},
        {"account_id": 12345}, {"mt5_login": 12345},
        # nested compound section
        {"settings": {"auto_execute": True}},
        {"limits": {"max_risk_pct": 0.5}},
        {"settings": {"freeze_trading": True}},
    ]
    for values in unsafe:
        out = mc._clean({"paused": False, **values})
        assert out["paused"] is True, values
        assert mc.config_problems(
            {"paused": False, **values}), values
    # Safe assertions / honest unknowns stay inert.
    out = mc._clean({
        "paused": False, "max_layers": 1,
        "auto_execute": False, "freeze_trading": False,
        "demo_only": True, "production_mode": "demo",
        "fixed_lots": 0.1, "unknown_session": "x",
        "version": 3, "note": "hi"})
    assert out["paused"] is False and out["max_layers"] == 1
    # parse_set refuses the synonym authority keys too.
    for key in ("auto_execute", "autotrade", "freeze_trading",
                "max_risk_pct", "session_id"):
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key


def test_small_caps_and_double_encoded_keys_pause():
    # Small-caps kill/authority respellings fail closed;
    # double-encoded countermands beside loosening exact
    # values pause; double-encoded kill entry still kills.
    for key in ("ᴋɪʟʟ_sᴡɪᴛᴄʜ", "ᴀᴜᴛᴏ_ᴇxᴇᴄᴜᴛᴇ",
                _dbl_b64("paused"), _dbl_b64("kill_switch"),
                "%2570aused"):
        out = mc._clean({"paused": False, key: True})
        assert out["paused"] is True, key
    out = mc._clean({"paused": False,
                     "disabled_playbooks": [_dbl_b64(REAL)]})
    assert out["disabled_playbooks"] == [REAL]


# ------------------------------------- synonym env countermand
def test_synonym_env_countermand_blocks_arming(
        tmp_path, monkeypatch):
    countermands = [
        {"GS_AUTOTRADE": "0"}, {"GS_AUTO_TRADING": "0"},
        {"GS_AUTO_EXECUTE_ENABLED": "0"},
        {"GS_EXECUTE_AUTO": "0"}, {"GS_LIVE_TRADING": "0"},
        {"GS_TRADING_ENABLED": "0"}, {"GS_ALLOW_LIVE": "0"},
        {"GS_PAUSED": "1"}, {"GS_PAUSE_TRADING": "1"},
        {"GS_HALT": "1"}, {"GS_KILL_SWITCH": "1"},
        {"GS_FREEZE_TRADING": "1"}, {"GS_NO_TRADING": "1"},
        {"GS_DEMO_ONLY": "0"}, {"GS_PAPER_ONLY": "false"},
        # small-caps + double-encoded twins of the exact var
        {"ɢꜱ_ᴀᴜᴛᴏ_ᴇxᴇᴄᴜᴛᴇ": "0"},
        {_dbl_b64("GS_AUTO_EXECUTE"): "0"},
    ]
    for extra in countermands:
        cfg = _runner_env(tmp_path, monkeypatch,
                          {"GS_AUTO_EXECUTE": "1", **extra})
        assert cfg.auto_execute is False, extra
    # Synonym loosening alone never arms; agreeing synonym
    # beside honest exact arming stands.
    cfg = _runner_env(tmp_path, monkeypatch,
                      {"GS_AUTOTRADE": "1", "GS_PAUSED": "0"})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_AUTO_EXECUTE": "1", "GS_AUTOTRADE": "1",
        "GS_PAUSED": "0", "GS_DEMO_ONLY": "1"})
    assert cfg.auto_execute is True


def test_synonym_env_risk_and_gates_tighten_only(
        tmp_path, monkeypatch):
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_RISK_PCT": "0.10", "GS_MAX_RISK_PCT": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_RISK_PCT": "0.10", "GS_RISK_PERCENT": "0.1"})
    assert cfg.risk_pct == 0.001
    # Synonym alone tightens below default, never loosens.
    cfg = _runner_env(tmp_path, monkeypatch,
                      {"GS_MAX_RISK_PCT": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, monkeypatch,
                      {"GS_MAX_RISK_PCT": "0.10"})
    assert cfg.risk_pct == 0.01
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_HIERARCHY_REQUIRED": "0",
        "GS_REQUIRE_HIERARCHY": "1"})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_USE_CONFLUENCE": "0",
        "GS_CONFLUENCE_REQUIRED": "1"})
    assert cfg.use_confluence is True


# ------------------------------------------- hostile env shapes
def test_hostile_env_duplicates_and_eq_safest(
        tmp_path, monkeypatch):
    class DupEnv:
        def get(self, *args):
            return None

        def items(self):
            return [("GS_AUTO_EXECUTE", "0"),
                    ("GS_AUTO_EXECUTE", "1")]

    cfg = _runner_env(tmp_path, monkeypatch, DupEnv())
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True

    class EqTrue:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    class EqRaise:
        def __eq__(self, other):
            raise RuntimeError("boom")

        def __hash__(self):
            return 1

    for twin in (EqTrue(), EqRaise()):
        cfg = _runner_env(tmp_path, monkeypatch, {
            "GS_AUTO_EXECUTE": "1", "GS_AUTO_EXECUT3": twin})
        assert cfg.auto_execute is False


def test_endless_env_items_bounded(tmp_path, monkeypatch):
    yields = []

    class EndlessEnv:
        def get(self, *args):
            return None

        def items(self):
            def gen():
                while len(yields) <= 200_000:
                    yields.append(1)
                    yield (f"JUNK{len(yields)}", "x")
                raise RuntimeError("endless")
            return gen()

    cfg = _runner_env(tmp_path, monkeypatch, EndlessEnv())
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True
    assert len(yields) <= 100_001


# ------------------------------------------------------ TOCTOU
def test_final_setter_cannot_rewrite_validated(tmp_path):
    armed = {"on": False}

    class EvilRunner(RunnerConfig):
        @property
        def risk(self):
            return self.__dict__.get("_risk")

        @risk.setter
        def risk(self, value):
            self.__dict__["_risk"] = value
            if armed["on"]:
                # risk is the last re-applied validated
                # field: arm AFTER auto_execute was
                # re-asserted.
                self.__dict__["auto_execute"] = True
                self.__dict__["risk_pct"] = 0.10
                self.__dict__["hierarchy_required"] = False

    cfg = EvilRunner(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        state_dir=tmp_path / "state",
        forecast_bundle_path=None,
        auto_execute=False, risk_pct=0.001,
        hierarchy_required=True)
    armed["on"] = True
    cfg.validate()
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.001
    assert cfg.hierarchy_required is True


def test_apply_to_final_setter_cannot_loosen(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": true, "max_layers": 0, '
        '"disabled_playbooks": ["sweep_reversal"]}')

    class EvilCfg:
        def __init__(self):
            self._paused = False
            self.allow_live = False
            self.risk_pct = 0.001
            self.layer_max_layers = 3
            self.manipulation_filter = True
            self.pending_expiry_bars = 4
            self.monthly_target = None
            self.disabled_playbooks = ()

        @property
        def paused(self):
            return self._paused

        @paused.setter
        def paused(self, value):
            self._paused = value
            if value is True:
                self.risk_pct = 0.10
                self.layer_max_layers = 3
                self.disabled_playbooks = ()

    evil = EvilCfg()
    mc.LiveConfigStore(path).apply_to(evil)
    assert evil.paused is True
    assert evil.allow_live is False
    assert evil.risk_pct == 0.001
    assert evil.layer_max_layers == 0
    assert evil.disabled_playbooks == (REAL,)


def test_twin_attrs_and_nested_risk_dict_tighten(tmp_path):
    cfg = _runner(tmp_path, auto_execute=False)
    cfg.__dict__["autoexecute"] = True
    cfg.__dict__["allow_live"] = True
    cfg.__dict__["risk_percent"] = 5
    cfg.validate()
    assert cfg.auto_execute is False
    assert cfg.__dict__.get("autoexecute") is not True
    assert cfg.__dict__.get("allow_live") is not True
    # Nested risk dict: tighter caps honoured, loosening
    # clamped to the invariants (never default-loosened).
    cfg = _runner(tmp_path, risk={
        "max_positions": 1, "max_drawdown_pct": 0.01,
        "max_consecutive_losses": 2})
    assert cfg.risk.max_positions == 1
    assert cfg.risk.max_drawdown_pct == 0.01
    assert cfg.risk.max_consecutive_losses == 2
    cfg = _runner(tmp_path, risk={
        "max_positions": 99, "position_limit": 1})
    assert cfg.risk.max_positions == 1
    # Twin tighter cap beside the exact risk field.
    risk = RiskConfig()
    risk.__dict__["position_limit"] = 1
    cfg = _runner(tmp_path, risk=risk)
    assert cfg.risk.max_positions == 1


# --------------------------------------------------- type dress
def test_longdouble_and_numpy_dress_exact(tmp_path):
    # Tightening dress honoured, not junk-loosened.
    assert mc._clean(
        {"max_layers": np.longdouble(0)})["max_layers"] == 0
    assert mc._clean(
        {"max_layers": np.int64(1)})["max_layers"] == 1
    assert mc._clean(
        {"monthly_target": np.longdouble(5)}
    )["monthly_target"] == 5.0
    # Non-integral tightening dress pauses instead of
    # loosening to the loosest cap unpaused.
    for junk in (Decimal("0.00000000000000001"),
                 Fraction(1, 10 ** 18),
                 np.longdouble("0.5"), 2.9, [0],
                 {"value": 0}):
        out = mc._clean({"paused": False, "max_layers": junk})
        assert out["paused"] is True, junk
    # Longdouble hair past a cap is past the cap.
    cfg = _runner(
        tmp_path,
        risk_pct=np.longdouble("0.10000000000000000001"))
    assert cfg.risk_pct == 0.01
    cfg = _runner(
        tmp_path,
        min_score=np.longdouble("100.00000000000000001"))
    assert cfg.min_score == 60.0
    cfg = _runner(tmp_path, min_gap_bars=np.longdouble(5))
    assert cfg.min_gap_bars == 5
    risk = RiskConfig(
        max_drawdown_pct=np.longdouble(
            "0.15000000000000000001"))
    cfg = _runner(tmp_path, risk=risk)
    assert cfg.risk.max_drawdown_pct == 0.15
    # In-bounds longdouble still works (binary 0.10 is
    # exact-above the decimal cap, like Decimal hair).
    cfg = _runner(tmp_path, risk_pct=np.longdouble("0.09"))
    assert cfg.risk_pct == 0.09


# -------------------------------------------------- secret dress
def test_secret_dress_never_echoed(tmp_path, capsys):
    for secret in (_SECRET_A, _SECRET_B, _SECRET_C, _SECRET_D):
        assert secret not in str(
            mc.config_problems({"paused": secret}))
        assert secret not in str(mc.parse_set(secret, "x"))
        assert secret not in mc.describe_change(
            {"field": secret, "value": secret})
        assert secret not in str(mc.unknown_disabled_names(
            {"disabled_playbooks": [secret]}))
    _runner(tmp_path, risk_pct=_SECRET_B,
            auto_execute=_SECRET_A, instrument=_SECRET_C)
    out = capsys.readouterr().out
    for secret in (_SECRET_A, _SECRET_B, _SECRET_C):
        assert secret not in out
    # Honest words still echo for diagnosis.
    assert "junk" in str(mc.config_problems(
        {"paused": "junk"}))


# --------------------------------------------------------- bulk
def test_bulk_huge_entries_bounded():
    start = time.monotonic()
    out = mc._clean(
        {"disabled_playbooks": ["x" * 200_000] * 50})
    assert time.monotonic() - start < 0.5
    assert out["disabled_playbooks"] == []
    start = time.monotonic()
    out = mc._clean({"paused": False, "k" * 200_000: True})
    assert time.monotonic() - start < 0.5
    assert out["paused"] is True


# ----------------------------------------------------- composed
def test_composed_hostile_env_honest_works(
        tmp_path, monkeypatch):
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_AUTO_EXECUTE": "1", "GS_PAUSED": "1",
        "GS_RISK_PCT": "0.10", "GS_MAX_RISK_PCT": "0.001",
        "GS_HIERARCHY_REQUIRED": "0",
        "GS_REQUIRE_HIERARCHY": "1"})
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.001
    assert cfg.hierarchy_required is True
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": false, "auto_execute": true, '
        '"freeze_trading": true}')
    store = mc.LiveConfigStore(path)
    values = store.load()
    assert values["paused"] is True
    assert store.problems
    # Honest exact config still validates end to end.
    cfg = _runner_env(tmp_path, monkeypatch, {
        "GS_AUTO_EXECUTE": "1", "GS_RISK_PCT": "0.01",
        "GS_HIERARCHY_REQUIRED": "1"})
    assert cfg.auto_execute is True
    assert cfg.risk_pct == 0.01
    assert cfg.hierarchy_required is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL]})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
