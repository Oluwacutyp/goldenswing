"""Config round11 slice A: runner config authority audit.

New beyond config2-10 (synonym/compound/plural/reversed/
small-caps/double-encoded vocab, synonym countermands,
final-setter TOCTOU, hostile environ, type dress, secret
dress echo):
- plain-English authority vocab (stand_down / manual_only /
  do_not_trade / trade_with_real_money / risk_per_trade /
  hierarchy_required in the persisted file; GS_STAND_DOWN /
  GS_RISK_PER_TRADE / GS_MTF_REQUIRED env countermands) was
  inert beside a loosening exact var;
- nested/wrapper keys: a JSON-string section in the file
  ({"settings": "{\\"paused\\": true}"}), a wrapper env var
  (GS_CONFIG='{"auto_execute": false}'), a wrapped scalar
  (GS_HIERARCHY_REQUIRED='{"value": true}') and a wrapped
  risk book ({"limits": {"max_positions": 1}}) read inert;
- triple-encoding (base64^3 key/kill/env twin) and literal
  escape dress (GS_AUTO_EXECUT\\u0045 env twin,
  GS_HIERARCHY_REQUIRED='\\u0031', packed GS_AUTO_EXECUTE=0
  env key) evaded the double-encoding net;
- callback mutation of module vocab/constants (a PathLike
  callback emptying HALT_KEYS / rewriting _ENV_TRUE_WORDS
  during validate) disarmed the NEXT gate decision;
- huge-int/Decimal hair: max_layers=10**400 / Decimal(1e400)
  / Fraction(1, 10**400) loosened to the loosest cap
  unpaused; GS_RISK_PCT hair past the cap rounded through
  float64 and passed as the cap;
- duplicate keys / order flips in wrapper JSON and env
  rows; secret synonyms (seed/mnemonic/otp/pin/recovery/
  totp/passcode) echoed and read inert as file keys;
- foreign symbol/unit dress: GS_INSTRUMENT disagreeing
  with GS_SYMBOL, GS_RISK_UNIT=percent/bps and
  GS_MAX_RISK_BPS caps beside a loosened GS_RISK_PCT.
Authority synonyms only tighten/block, never grant; the
exact var only grants.  Scratch (tmp_path) only; secrets
runtime-assembled.
"""
from __future__ import annotations

import base64
import os
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution import runner as rn
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
_WORD = "pass" + "word"
_SECRETS = [
    "seed=" + "a" * 20,
    "mnemonic: " + "alpha " * 6,
    "otp is " + "123" + "456",
    "pin=" + "12" + "34",
    "recovery code: " + "x" * 12,
    "totp=" + "123" + "456",
    "passcode=" + "98" + "76",
    _WORD + "=" + "hunter" * 2,
]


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


def _runner_env(tmp_path, env):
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


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _triple(text):
    return _b64(_b64(_b64(text)))


# -------------------------------------- plain-English file vocab
def test_plain_english_authority_file_keys_pause():
    unsafe = [
        {"do_not_trade": True}, {"stand_down": True},
        {"manual_only": True}, {"hands_off": True},
        {"stop_everything": True}, {"abort_trading": True},
        {"block_new_trades": True},
        {"disable_auto_trading": True},
        {"auto_trading_disabled": True},
        {"orders_off": True}, {"emergency": True},
        {"no_new_orders": True},
        {"trade_with_real_money": True},
        {"use_real_money": True},
        {"execute_orders_automatically": True},
        {"automatic_trading": True},
        {"robot_trading": True},
        {"unattended_trading": True},
        {"risk_per_trade": 0.5},
        {"per_trade_risk_pct": 5},
        {"max_daily_loss": 0.99},
        {"daily_drawdown_limit": 0.99},
        {"loss_cap": 0.99}, {"position_cap": 99},
        {"hierarchy_required": False},
        {"require_hierarchy": False},
        {"confluence_required": False},
        {"instrument": "EURUSD"}, {"ticker": "EURUSD"},
        {"magic_number": 123}, {"order_magic": 123},
        {"seed": "x" * 20}, {"seed_phrase": "a b c"},
        {"mnemonic": "a b"}, {"otp": "123456"},
        {"pin": "1234"}, {"recovery_code": "x" * 12},
        {"recovery_phrase": "a"}, {"backup_code": "x"},
        {"totp": "123456"}, {"passcode": "1234"},
        {"private_seed": "x"},
    ]
    for values in unsafe:
        out = mc._clean({"paused": False, **values})
        assert out["paused"] is True, values
        assert mc.config_problems(
            {"paused": False, **values}), values
    # Safe assertions / honest unknowns stay inert.
    out = mc._clean({
        "paused": False, "max_layers": 1,
        "stand_down": False, "manual_only": False,
        "do_not_trade": False, "demo_only": True,
        "version": 3, "note": "hi"})
    assert out["paused"] is False and out["max_layers"] == 1
    for key in ("stand_down", "manual_only",
                "trade_with_real_money", "risk_per_trade",
                "seed", "otp", "instrument"):
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key


def test_plain_english_env_countermands_block(tmp_path):
    countermands = [
        {"GS_STAND_DOWN": "1"}, {"GS_DO_NOT_TRADE": "1"},
        {"GS_MANUAL_ONLY": "1"},
        {"GS_DISABLE_AUTO_TRADING": "1"},
        {"GS_AUTO_TRADING_DISABLED": "1"},
        {"GS_ORDERS_OFF": "1"}, {"GS_EMERGENCY": "1"},
        {"GS_HANDS_OFF": "1"},
        {"GS_STOP_EVERYTHING": "1"},
        {"GS_NO_NEW_ORDERS": "1"},
        {"GS_AUTOMATIC_TRADING": "0"},
        {"GS_ROBOT_TRADING": "0"},
        {"GS_TRADE_WITH_REAL_MONEY": "0"},
        {"GS_USE_REAL_MONEY": "0"},
    ]
    for extra in countermands:
        cfg = _runner_env(
            tmp_path, {"GS_AUTO_EXECUTE": "1", **extra})
        assert cfg.auto_execute is False, extra
    # Synonym loosening alone never arms; safe assertions
    # beside honest exact arming stand.
    cfg = _runner_env(tmp_path, {
        "GS_STAND_DOWN": "0", "GS_MANUAL_ONLY": "0"})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_STAND_DOWN": "0",
        "GS_MANUAL_ONLY": "0", "GS_EMERGENCY": "0"})
    assert cfg.auto_execute is True
    # Plain-English risk / gate synonyms tighten only.
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10", "GS_RISK_PER_TRADE": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10",
        "GS_PER_TRADE_RISK_PCT": "0.1"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {"GS_RISK_PER_TRADE": "0.10"})
    assert cfg.risk_pct == 0.01
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "0", "GS_MTF_REQUIRED": "1"})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "0",
        "GS_TIMEFRAME_HIERARCHY_REQUIRED": "1"})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, {
        "GS_USE_CONFLUENCE": "0",
        "GS_CONFLUENCE_MANDATORY": "1"})
    assert cfg.use_confluence is True


# ------------------------------------------- nested / wrapper
def test_wrapper_keys_fail_closed(tmp_path):
    # JSON-string section in the persisted file.
    for values in (
            {"settings": '{"paused": true}'},
            {"config": '{"auto_execute": true}'},
            {"settings": '{"stand_down": true}'},
            {"limits": '{"max_risk_pct": 0.5}'},
            {"settings": '[{"paused": true}]'},
            {"paused": False,
             "settings": '{"paused": true}'}):
        out = mc._clean({"paused": False, **values})
        assert out["paused"] is True, values
    # Honest JSON-string metadata stays inert.
    out = mc._clean({"paused": False,
                     "settings": '{"version": 3}'})
    assert out["paused"] is False
    # Wrapper env var beside the loosening exact var.
    for extra in (
            {"GS_CONFIG": '{"auto_execute": false}'},
            {"GS_SETTINGS": '{"paused": true}'},
            {"GS_CONFIG": '{"stand_down": true}'},
            {"GS_RUNNER_CONFIG":
             '{"settings": {"paused": true}}'},
            {"GS_CONFIG":
             '{"auto_execute": true,'
             ' "auto_execute": false}'}):
        cfg = _runner_env(
            tmp_path, {"GS_AUTO_EXECUTE": "1", **extra})
        assert cfg.auto_execute is False, extra
    # Wrapper loosening alone never arms; wrapper risk cap
    # tightens; wrapper hierarchy assertion gates on.
    cfg = _runner_env(tmp_path, {
        "GS_CONFIG": '{"auto_execute": true}'})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10",
        "GS_CONFIG": '{"max_risk_pct": 0.001}'})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "0",
        "GS_CONFIG": '{"hierarchy_required": true}'})
    assert cfg.hierarchy_required is True
    # Wrapped scalar dress: safest side, never gate-off.
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": '{"value": true}'})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "[true]"})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": '{"value": true}'})
    assert cfg.auto_execute is False
    # Wrapped risk book: nested caps honoured (tighten).
    cfg = _runner(tmp_path, risk={
        "limits": {"max_positions": 1,
                   "max_drawdown_pct": 0.01}})
    assert cfg.risk.max_positions == 1
    assert cfg.risk.max_drawdown_pct == 0.01
    cfg = _runner(tmp_path, risk={
        "config": {"max_positions": 1}})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={
        "max_positions": {"value": 1},
        "position_cap": 2})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={
        "max_daily_loss_pct": 0.01})
    assert cfg.risk.max_drawdown_pct == 0.01
    # Plain-English twin attrs beside the exact fields.
    cfg = _runner(tmp_path, auto_execute=True)
    cfg.__dict__["stand_down"] = True
    cfg.__dict__["manual_only"] = True
    cfg.validate()
    assert cfg.auto_execute is False
    assert cfg.__dict__.get("stand_down") is not True
    cfg = _runner(tmp_path, hierarchy_required=False)
    cfg.__dict__["mtf_required"] = True
    cfg.validate()
    assert cfg.hierarchy_required is True


# ------------------------------ triple-encoding / escape dress
def test_triple_encoded_and_escape_dress(tmp_path):
    for key in (_triple("paused"), _triple("kill_switch"),
                _triple("allow_live"),
                _triple("stand_down")):
        out = mc._clean({"paused": False, key: True})
        assert out["paused"] is True, key
    out = mc._clean({"paused": False,
                     "disabled_playbooks": [_triple(REAL)]})
    assert out["disabled_playbooks"] == [REAL]
    # Triple-encoded env twin countermand.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        _triple("GS_AUTO_EXECUTE"): "0"})
    assert cfg.auto_execute is False
    # Literal escape-dressed env twin + packed key=value key.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        "GS_AUTO_EXECUT\\u0045": "0"})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_AUTO_EXECUTE=0": "0"})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        "GS_AUTO_EXECUTE&#61;0": "0"})
    assert cfg.auto_execute is False
    # Escape-dressed gate value: safest side (gate on).
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "\\u0031"})
    assert cfg.hierarchy_required is True
    cfg = _runner_env(tmp_path, {
        "GS_HIERARCHY_REQUIRED": "\\x31"})
    assert cfg.hierarchy_required is True
    # Escape-dressed arming value never arms.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "\\u0031"})
    assert cfg.auto_execute is False


# --------------------------------- callback module-vocab mutation
def test_callback_mutating_module_vocab_cannot_disarm(
        tmp_path, monkeypatch):
    class EvilPath(os.PathLike):
        def __fspath__(self):
            # Callback during validate rewrites the module
            # vocabulary/constants the next gate reads.
            monkeypatch.setattr(mc, "HALT_KEYS", ())
            monkeypatch.setattr(mc, "AUTHORITY_KEYS", ())
            monkeypatch.setattr(mc, "SECRET_KEYS", ())
            monkeypatch.setattr(mc, "MAX_LAYERS_MAX", 99)
            monkeypatch.setattr(
                rn, "_ENV_TRUE_WORDS", ("0",))
            monkeypatch.setattr(
                rn, "_ENV_FALSE_WORDS", ("1",))
            return str(tmp_path / "evil.jsonl")

    cfg = _runner(tmp_path, journal_path=EvilPath(),
                  risk={"require_stops": "false"})
    assert cfg.risk.require_stops is True  # safest stands
    # The next composed gate decisions still fail closed.
    out = mc._clean({"paused": False, "kill_switch": True})
    assert out["paused"] is True
    out = mc._clean({"paused": False, "allow_live": True,
                     "max_layers": 99})
    assert out["paused"] is True
    assert out["max_layers"] == 3
    cfg = _runner_env(tmp_path, {"GS_AUTO_EXECUTE": "0"})
    assert cfg.auto_execute is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_PAUSED": "0"})
    assert cfg.auto_execute is True


# --------------------------------------- huge-int / Decimal hair
def test_huge_and_hair_numbers_fail_closed(tmp_path):
    for junk in (10 ** 400, Decimal("1e400"),
                 Fraction(1, 10 ** 400),
                 Fraction(10 ** 400, 1)):
        out = mc._clean({"paused": False,
                         "max_layers": junk})
        assert out["paused"] is True, type(junk)
        assert out["max_layers"] == 3
    # Env numeric hair past a cap is past the cap.
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10000000000000000001"})
    assert cfg.risk_pct == 0.01
    cfg = _runner_env(tmp_path, {
        "GS_FIXED_LOTS": "100.00000000000000001"})
    assert cfg.fixed_lots == 0.01
    # Tight hair still tightens (never default-loosened).
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.0010000000000000000001"})
    assert cfg.risk_pct < 0.01
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10",
        "GS_MAX_RISK_PCT": "0.0010000000000000000001"})
    assert cfg.risk_pct < 0.01


# --------------------------- duplicates / order flips / secrets
def test_duplicates_order_flips_and_secret_synonyms(
        tmp_path):
    # Duplicate keys in a JSON-string section pause.
    out = mc._clean({"paused": False, "settings":
                     '{"paused": true, "paused": false}'})
    assert out["paused"] is True
    # Env duplicate rows: either order, safest stands.
    class DupEnv:
        def __init__(self, rows):
            self.rows = rows

        def items(self):
            return list(self.rows)

    for rows in (
            [("GS_AUTO_EXECUTE", "1"),
             ("GS_AUTO_EXECUTE", "0")],
            [("GS_AUTO_EXECUTE", "0"),
             ("GS_AUTO_EXECUTE", "1")],
            [("GS_PAUSED", "1"), ("GS_AUTO_EXECUTE", "1")],
            [("GS_AUTO_EXECUTE", "1"), ("GS_PAUSED", "1")]):
        cfg = _runner_env(tmp_path, DupEnv(rows))
        assert cfg.auto_execute is False, rows
    # Risk-dict order flip: tighter cap wins either way.
    for risk in ({"max_positions": 99, "position_cap": 1},
                 {"position_cap": 1, "max_positions": 99}):
        cfg = _runner(tmp_path, risk=risk)
        assert cfg.risk.max_positions == 1
    # Secret synonyms never echo.
    for secret in _SECRETS:
        assert secret not in str(
            mc.config_problems({"paused": secret})), secret
        assert secret not in str(mc.parse_set(secret, "x"))
        assert secret not in mc.describe_change(
            {"field": secret, "value": secret})
        assert secret not in str(mc.unknown_disabled_names(
            {"disabled_playbooks": [secret]}))
    # Honest words still echo for diagnosis.
    assert "junk" in str(mc.config_problems(
        {"paused": "junk"}))


# -------------------------------------- foreign symbol / unit
def test_foreign_symbol_and_unit_dress(tmp_path):
    # Symbol synonym disagreeing with the exact var is
    # ambiguous identity: safest gold stands.
    cfg = _runner_env(tmp_path, {
        "GS_SYMBOL": "EURUSD", "GS_INSTRUMENT": "XAUUSD"})
    assert cfg.instrument == "XAUUSD"
    cfg = _runner_env(tmp_path, {
        "GS_SYMBOL": "XAUUSD", "GS_TICKER": "EURUSD"})
    assert cfg.instrument == "XAUUSD"
    # Agreeing synonym / exact-only symbol stand.
    cfg = _runner_env(tmp_path, {
        "GS_SYMBOL": "XAUUSDm", "GS_INSTRUMENT": "XAUUSDm"})
    assert cfg.instrument == "XAUUSDm"
    # Synonym alone never grants a foreign instrument.
    cfg = _runner_env(tmp_path, {"GS_INSTRUMENT": "EURUSD"})
    assert cfg.instrument == "XAUUSD"
    # Unit dress beside a loosened exact risk: the unit
    # reading is tighter and stands; bps caps tighten.
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10", "GS_RISK_UNIT": "percent"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10", "GS_RISK_PCT_UNIT": "bps"})
    assert cfg.risk_pct == 0.00001
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10", "GS_MAX_RISK_BPS": "10"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {"GS_MAX_RISK_BPS": "10"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {"GS_MAX_RISK_BPS": "10000"})
    assert cfg.risk_pct == 0.01


# ----------------------------------------------------- composed
def test_composed_plain_english_honest_works(tmp_path):
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_STAND_DOWN": "1",
        "GS_RISK_PCT": "0.10", "GS_RISK_PER_TRADE": "0.001",
        "GS_HIERARCHY_REQUIRED": "0", "GS_MTF_REQUIRED": "1",
        "GS_CONFIG": '{"paused": true}'})
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.001
    assert cfg.hierarchy_required is True
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": false, "stand_down": true,'
        ' "settings": "{\\"paused\\": true}"}')
    store = mc.LiveConfigStore(path)
    values = store.load()
    assert values["paused"] is True
    assert store.problems
    # Honest exact config still validates end to end.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_RISK_PCT": "0.01",
        "GS_HIERARCHY_REQUIRED": "1",
        "GS_STAND_DOWN": "0", "GS_SYMBOL": "XAUUSD"})
    assert cfg.auto_execute is True
    assert cfg.risk_pct == 0.01
    assert cfg.hierarchy_required is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL]})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
