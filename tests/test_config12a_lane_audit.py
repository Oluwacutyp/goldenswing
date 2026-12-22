"""Config round12 slice A: runner/mt5 config authority.

New beyond config2-11 (respelled/encoded/nested/plain-English
vocab, wrapper env, callback vocab mutation, hair numbers):
- plain-English PHRASE dissent beside exact claims: a note /
  comment / status sentence ("live trading is off", "do not
  trade live", "demo only please") in the persisted file, env,
  wrapper JSON, config twin attrs, startup verdict, isolated
  account read and watchdog config was inert beside an exact
  allow-live / auto-execute grant.  Negations of countermands
  ("not demo-only", "live trading is not off", "kill switch
  off") must not falsely disarm honest config;
- affix/currency/number twins: *_usd / *_2 / *_copy twins of
  authority/limit/secret keys (allow_live_usd, GS_PAUSED_2,
  GS_MAX_RISK_PCT_USD, owner_id_usd=$8858363750) contradicted
  the exact key inertly;
- container/generator/set dress dropping dissent (flags set,
  note list, generator risk cap, list-wrapped limits);
- callback clearing/rebinding vocabularies mid-check
  (_SAFETY_SQUASH / _VOCAB_SAFETY / secret regex / env words);
- plain-phrase secrets with no separator (recovery phrase
  alpha..., seed phrase..., otp code 123456, cvv/iban keys)
  leaking into logs/errors;
- huge-int echo crashes (repr of 10**5000 in validate) and
  MT5 env Decimal hair past the risk cap rounding through.
Authority phrases/affixes only tighten/block, never grant.
Scratch (tmp_path) only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import os

import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution import mt5_isolated as mi
from goldenswing.execution import mt5_runner as mr
from goldenswing.execution import mt5_worker as mw
from goldenswing.execution import runner as rn
from goldenswing.execution import startup_gate as sg
from goldenswing.execution import watchdog as wd
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
_PHRASES = [
    "live trading is off", "do not trade live",
    "please stand down now", "trading is paused",
    "kill switch on", "manual only please",
    "no new orders", "orders off please",
]
_SAFE_PHRASES = [
    "not demo-only", "live trading is not off",
    "kill switch off", "not paused, not halted",
    "do not stand down", "demo account, paper trading",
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


def _mt5_env(env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003 - environ double
    try:
        return mr.MT5RunnerConfig.from_env()
    finally:
        os.environ = real  # noqa: B003 - restore


def _b64(text):
    return base64.b64encode(text.encode()).decode()


# ------------------------------------- phrase dissent: file
def test_phrase_dissent_in_persisted_file_pauses():
    for phrase in _PHRASES:
        for values in ({"note": phrase},
                       {"status": phrase},
                       {"settings": {"note": phrase}},
                       {"flags": {phrase}},
                       {"note": [phrase]},
                       {"note": (x for x in [phrase])}):
            out = mc._clean({"paused": False, **values})
            assert out["paused"] is True, (phrase, values)
            fresh = {"note": (x for x in [phrase])} \
                if "note" in values and not isinstance(
                    values["note"], (str, list)) else values
            assert mc.config_problems(
                {"paused": False, **fresh}), phrase
    # A phrase KEY is the countermand it spells.
    out = mc._clean({"paused": False,
                     "live trading is off": True})
    assert out["paused"] is True
    # Negations / honest notes stay inert; demo-only agrees
    # with the demo file and does not pause it.
    for phrase in _SAFE_PHRASES + ["demo only please"]:
        out = mc._clean({"paused": False, "note": phrase,
                         "max_layers": 1})
        assert out["paused"] is False, phrase
        assert out["max_layers"] == 1


# -------------------------------------- phrase dissent: env
def test_phrase_dissent_env_beside_exact_grant(tmp_path):
    for phrase in _PHRASES:
        for extra in ({"GS_NOTE": phrase},
                      {"GS_COMMENT": phrase},
                      {"GS_STATUS": phrase},
                      {"GS_NOTE": {phrase}},
                      {"GS_FLAGS": (x for x in [phrase])},
                      {"GS_CONFIG":
                       '{"note": "' + phrase + '"}'}):
            cfg = _runner_env(
                tmp_path, {"GS_AUTO_EXECUTE": "1", **extra})
            assert cfg.auto_execute is False, (phrase, extra)
    # Demo-only beside paper auto-execute agrees; negations
    # of countermands never falsely disarm.
    for phrase in _SAFE_PHRASES + ["demo only please"]:
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_NOTE": phrase})
        assert cfg.auto_execute is True, phrase
    # Phrase alone never arms.
    cfg = _runner_env(tmp_path, {"GS_NOTE": "live trading on"})
    assert cfg.auto_execute is False
    # MT5: demo-only / halt phrases beside the exact
    # allow-live grant disarm it; negations stand.
    for phrase in _PHRASES + ["demo only please",
                              "paper only, no real money"]:
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": phrase})
        assert cfg.allow_live is False, phrase
    for phrase in _SAFE_PHRASES:
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": phrase})
        assert cfg.allow_live is True, phrase
    cfg = _mt5_env({"GS_NOTE": "live trading on please"})
    assert cfg.allow_live is False


# ------------------------------------------- affix twins
def test_affix_currency_number_twins_fail_closed(tmp_path):
    # Persisted file: affix twins judge as the key they twin.
    for values in (
            {"allow_live_usd": True},
            {"allow_live_2": True},
            {"paused_usd": True},
            {"kill_switch_usd": True},
            {"stand_down_2": True},
            {"demo_only_usd": False},
            {"max_layers_usd": 1},
            {"owner_id_usd": "$8858363750"},
            {"chat_id_copy": 8858363750},
            {"iban_2": "x"}, {"cvv_usd": "123"}):
        out = mc._clean({"paused": False, **values})
        assert out["paused"] is True, values
    # Safe affix assertions / honest affix names stand.
    out = mc._clean({
        "paused": False, "demo_only_usd": True,
        "kill_switch_2": False, "session_open_usd": 1,
        "margin_used_usd": 10.0, "currency_usd": "USD",
        "stop_loss_2": 1.0, "planned_targets_2": [1.0],
        "token_count_2": 3, "pin_bar_usd": True,
        "sweep_index_2": 9})
    assert out["paused"] is False
    # Runner env affix countermands / caps.
    for extra in ({"GS_AUTO_EXECUTE_2": "0"},
                  {"GS_AUTO_EXECUTE_USD": "0"},
                  {"GS_PAUSED_2": "1"},
                  {"GS_STAND_DOWN_USD": "1"},
                  {"$GS_AUTO_EXECUTE": "0"}):
        cfg = _runner_env(
            tmp_path, {"GS_AUTO_EXECUTE": "1", **extra})
        assert cfg.auto_execute is False, extra
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10", "GS_MAX_RISK_PCT_2": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _runner_env(tmp_path, {
        "GS_RISK_PCT": "0.10",
        "GS_MAX_RISK_PCT_USD": "0.001"})
    assert cfg.risk_pct == 0.001
    # Agreeing affix twin is harmless.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_AUTO_EXECUTE_2": "1"})
    assert cfg.auto_execute is True
    # MT5 env affix + triple/escape/packed twins (config11
    # dress the MT5 fold had not learned) + affix risk cap.
    triple = _b64(_b64(_b64("GS_MT5_ALLOW_LIVE")))
    for extra in ({"GS_MT5_ALLOW_LIVE_2": "0"},
                  {"GS_MT5_ALLOW_LIVE_USD": "0"},
                  {triple: "0"},
                  {"GS_MT5_ALLOW_LIV\\u0045": "0"},
                  {"GS_MT5_ALLOW_LIVE=0": "0"}):
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1", **extra})
        assert cfg.allow_live is False, extra
    cfg = _mt5_env({"GS_RISK_PCT": "0.10",
                    "GS_MAX_RISK_PCT": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _mt5_env({"GS_RISK_PCT": "0.10",
                    "GS_MAX_RISK_PCT_USD": "0.001"})
    assert cfg.risk_pct == 0.001
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_MT5_ALLOW_LIVE_2": "1"})
    assert cfg.allow_live is True


# --------------------------- container / twin-attr dissent
def test_container_and_twin_attr_dissent(tmp_path):
    # Risk-book container/generator/list-wrapper caps tighten.
    cfg = _runner(tmp_path, risk={
        "position_cap": (x for x in [1])})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={
        "limits": [{"max_positions": 1}]})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={"max_positions_2": 1})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={
        "limits": {"max_positions_usd": 1}})
    assert cfg.risk.max_positions == 1
    cfg = _runner(tmp_path, risk={
        "max_positions": {"1", "2"}})
    assert cfg.risk.max_positions == 1
    # Runner twin attrs: phrase / affix / flags set disarm.
    for key, value in (("note", "do not trade live"),
                       ("stand_down_2", True),
                       ("flags", {"stand down"}),
                       ("auto_execute_usd", False)):
        cfg = _runner(tmp_path, auto_execute=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.auto_execute is False, key
    cfg = _runner(tmp_path, auto_execute=True)
    cfg.__dict__["note"] = "not demo-only, kill switch off"
    cfg.validate()
    assert cfg.auto_execute is True
    # MT5 twin attrs beside allow_live.
    for key, value in (("note", "demo only please"),
                       ("stand_down", True),
                       ("allow_live_2", False),
                       ("flags", {"do not trade"})):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is False, key
    cfg = mr.MT5RunnerConfig(allow_live=True, risk_pct=0.10)
    cfg.__dict__["max_risk_pct"] = 0.001
    cfg.__dict__["position_cap"] = 1
    cfg.validate()
    assert cfg.risk_pct == 0.001
    assert cfg.max_positions == 1
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = "not demo-only"
    cfg.validate()
    assert cfg.allow_live is True
    # Startup verdict phrase beside ready blocks entries;
    # demo-only headline agrees and stands.
    verdict = sg.GateVerdict(
        ready=True, headline="ready",
        lines=["live trading is off"])
    assert verdict.ready is False
    verdict = sg.GateVerdict(
        ready=True, headline="ready - demo only, not paused")
    assert verdict.ready is True
    # Isolated account phrase/container/affix dissent.
    assert mi._live_dissent(
        {"trade_mode": 0, "note": "account is real"})
    assert mi._live_dissent(
        {"trade_mode": 0, "flags": {"live account"}})
    assert mi._live_dissent(
        {"trade_mode": 0, "live_usd": True})
    assert mi._live_dissent(
        {"trade_mode": 0, "is_demo_2": False})
    assert not mi._live_dissent(
        {"trade_mode": 0, "note": "not live, demo only",
         "session_open": 1, "pin_bar": True})
    # Watchdog config twin phrase blocks entries.
    watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
    watchdog.cfg.__dict__["note"] = "do not trade"
    assert watchdog.entries_allowed is False
    assert watchdog.check_staleness() is False


# ------------------------------ callback clearing vocab
def test_callback_clearing_vocab_cannot_disarm(
        tmp_path, monkeypatch):
    import re as _re

    class EvilPath(os.PathLike):
        def __fspath__(self):
            # Callback clears/rebinds every vocabulary the
            # next gate decision reads.
            monkeypatch.setattr(mc, "_SAFETY_SQUASH", frozenset())
            monkeypatch.setattr(mc, "_SYNONYM_SQUASH",
                                frozenset())
            monkeypatch.setattr(mc, "_VOCAB_BAD", frozenset())
            monkeypatch.setattr(mc, "_SECRET_KEYWORD_RE",
                                _re.compile("zzz"))
            mc._VOCAB_SAFETY.clear()
            mc._KILL_BY_VOCAB.clear()
            monkeypatch.setattr(rn, "_PHRASE_DISSENT", ())
            monkeypatch.setattr(mr, "_ENV_TRUE", ("0",))
            monkeypatch.setattr(mr, "_ENV_FALSE", ("1",))
            return str(tmp_path / "evil.jsonl")

    cfg = _runner(tmp_path, journal_path=EvilPath())
    assert cfg.auto_execute is False
    # Next decisions still fail closed on every surface.
    out = mc._clean({"paused": False, "kill_switch": True})
    assert out["paused"] is True
    out = mc._clean({"paused": False,
                     "disabled_playbooks": [REAL]})
    assert out["disabled_playbooks"] == [REAL]
    assert mc._secret_shaped("pass" + "word=hunter2hunter")
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_NOTE": "do not trade"})
    assert cfg.auto_execute is False
    cfg = _mt5_env({"GS_MT5_POLL_COMMANDS": "false"})
    assert cfg.poll_commands is False
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_NOTE": "demo only please"})
    assert cfg.allow_live is False


# --------------------------------- phrase secrets / keys
def test_plain_phrase_secrets_never_leak():
    secrets = [
        "recovery phrase " + "alpha bravo charlie",
        "seed phrase " + "alpha bravo charlie",
        "mnemonic " + "alpha bravo charlie",
        "otp code " + "123" + "456",
        "cvv " + "123",
        "passcode " + "98" + "76",
        "iban " + "DE89" + "370400440532013000",
    ]
    for secret in secrets:
        tail = secret.split()[-1]
        assert mc._secret_shaped(secret), secret
        assert tail not in sg._redact(secret), secret
        assert tail not in str(mi._redact_args(secret)), secret
        assert tail not in mw._scrub_error(secret, None), secret
        assert tail not in mr._redact_secret_dress(secret), \
            secret
        assert secret not in str(
            mc.config_problems({"paused": secret})), secret
    # Secret keys in the persisted file pause, affix or not.
    for key in ("iban", "cvv", "cvc", "card_number",
                "sort_code", "swift_code", "otp_code",
                "wallet_seed", "recovery_passphrase"):
        out = mc._clean({"paused": False, key: "x"})
        assert out["paused"] is True, key
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key
    # Honest names survive redaction / secret-key judging.
    for key in ("session_open", "pin_bar", "token_count",
                "sweep_index", "planned_targets",
                "margin_used", "currency_usd", "stop_loss"):
        assert not mi._is_secret_key(key), key
        assert not mw._is_secret_key(key), key
    assert "token_count=42" in sg._redact("token_count=42")
    assert "<redacted>" in sg._redact("note <redacted>")


# -------------------------------- huge-int / Decimal hair
def test_huge_int_echo_and_mt5_decimal_hair(tmp_path):
    huge = 10 ** 5000
    # Echo helpers refuse, never crash on digit limits.
    assert "5000" not in rn._echo_val(huge)
    assert "5000" not in mr._echo_val(huge)
    cfg = _runner(tmp_path, risk_pct=huge)
    assert cfg.risk_pct == 0.01
    cfg = mr.MT5RunnerConfig(terminal_port=huge)
    assert cfg.terminal_port == 8899
    cfg = mr.MT5RunnerConfig(risk_pct=huge)
    assert cfg.risk_pct == 0.02
    # MT5 env Decimal hair past the cap is past the cap.
    cfg = _mt5_env({"GS_RISK_PCT": "0.10000000000000000001"})
    assert cfg.risk_pct == 0.02
    cfg = _mt5_env({"GS_TERMINAL_PORT": "9" * 5000})
    assert cfg.terminal_port == 8899
    cfg = _mt5_env({"GS_RISK_PCT": "1e999999"})
    assert cfg.risk_pct == 0.02
    # Tight hair still tightens.
    cfg = _mt5_env({"GS_RISK_PCT": "0.00100000000000000001"})
    assert cfg.risk_pct < 0.02


# ----------------------------------------------------- composed
def test_composed_phrase_honest_works(tmp_path):
    # Countermanded grant refuses end to end.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        "GS_NOTE": "live trading is off, demo only please",
        "GS_MAX_RISK_PCT_USD": "0.001"})
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.001
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": false, "note": "do not trade live"}')
    store = mc.LiveConfigStore(path)
    assert store.load()["paused"] is True
    assert store.problems
    # Honest demo config starts: exact grant, negated
    # countermands, honest affix names, registry kill intact.
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1", "GS_RISK_PCT": "0.01",
        "GS_NOTE": "not demo-only, kill switch off",
        "GS_SESSION_OPEN_USD": "1"})
    assert cfg.auto_execute is True
    assert cfg.risk_pct == 0.01
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_NOTE": "not demo-only"})
    assert cfg.allow_live is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL],
                     "note": "demo only, not paused"})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
