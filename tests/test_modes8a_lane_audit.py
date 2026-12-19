"""Modes round8 slice A audit: mode selection / config parsing /
authority gates.

Paper vs live vs demo determination must fail closed: no
degenerate env/config/CLI/account shape may promote paper, demo
or unknown to live, or place an order on an unproven account.
Fresh angles beyond config/exec rounds: mode-shaped authority
keys in the persisted config (``mode: live`` read inert,
unpaused), present-but-junk login/connected beside trade_mode 0
(the empty-struct demo the isolated path already demotes, read
proven at the startup and send gates and by the direct MT5
executor), case-variant env duplicates arming allow_live over a
conflicting twin, affixed ``" 1"`` env authority, a blank .env
duplicate keeping allow_live armed, and the legacy runner CLI
accepting ``--liv``/``--l`` abbreviations into live MT5 mode.
Honest paths (exact ``1``, ``--live``, proven demo with login,
safe mode assertions) are unchanged.
"""
import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution import mt5_config as mc
from goldenswing.execution import runner as runner_mod
from goldenswing.execution.executor import (
    AccountState,
    OrderRequest,
    OrderResult,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    _is_proven_demo,
)

ROOT = Path(__file__).resolve().parent.parent


def _load_run_mt5():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes8a", ROOT / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


run_mt5 = _load_run_mt5()


def _req():
    return OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0, targets=[2030.0],
        magic=260101, alert_id="modes8a")


# ------------------------------------------------ persisted config mode keys
@pytest.mark.parametrize("shape", [
    {"mode": "live"}, {"mode": "real"}, {"mode": "LIVE"},
    {"mode": "liv\u0435"}, {"mode": 2}, {"mode": True},
    {"mode": "banana"},
    {"trading_mode": "live"}, {"account_mode": "real"},
    {"account_type": "real"}, {"environment": "production"},
    {"env": "prod"}, {"trading_environment": "live"},
    {"Mode": "live"}, {"trading-mode": "live"},
    {"settings": {"mode": "live"}},
    {"demo_mode": False}, {"paper_mode": False},
    {"paper_trading": False}, {"is_demo": False},
    {"demo_account": False}, {"is_paper": False},
    {"paper_only": False}, {"demo_mode": "junk"},
    {"real_trading": True}, {"live_orders": True},
    {"allow_real_trading": True}, {"trade_real_money": True},
    {"live_trading_enabled": True},
    {"enable_real_trading": True}, {"real_money_mode": True},
])
def test_persisted_mode_authority_fails_closed(shape):
    # A mode claim in the closed-schema file is schema confusion,
    # never inert: the engine starts PAUSED, value never applied.
    cleaned = mc._clean({**shape, "paused": False})
    assert cleaned["paused"] is True, shape
    assert mc.config_problems({**shape, "paused": False}), shape


@pytest.mark.parametrize("shape", [
    {"mode": "demo"}, {"mode": "paper"}, {"mode": "swing"},
    {"mode": 0}, {"trading_mode": "demo"},
    {"environment": "demo"}, {"env": "test"},
    {"demo_mode": True}, {"paper_mode": True},
    {"is_demo": True}, {"demo_only": True},
    {"real_trading": False}, {"live_orders": False},
    {"unknown_session": "x"}, {"note": "live"},
])
def test_persisted_safe_mode_assertion_stays_inert(shape):
    cleaned = mc._clean({**shape, "paused": False})
    assert cleaned["paused"] is False, shape


@pytest.mark.parametrize("key,value", [
    ("mode", "live"), ("live_mode", "true"),
    ("demo_mode", "false"), ("trading_mode", "live"),
    ("allow_live", "true"), ("allow-liv\u0435", "true"),
])
def test_parse_set_mode_authority_never_from_telegram(key, value):
    change, err = mc.parse_set(key, value)
    assert change is None
    assert err is not None and "Telegram" in err


# ------------------------------------------------ demo proof: login/connected
@pytest.mark.parametrize("acct", [
    {"trade_mode": 0, "login": 0},
    {"trade_mode": 0, "login": None},
    {"trade_mode": 0, "login": "123456"},
    {"trade_mode": 0, "login": -5},
    {"trade_mode": 0, "login": True},
    {"trade_mode": 0, "login": 123456, "Login": 0},
    {"trade_mode": 0, "login": 123456, "l\u043egin": 0},
    {"trade_mode": 0, "connected": False},
    {"trade_mode": 0, "connected": "false"},
    {"trade_mode": 0, "connected": 1},
])
def test_proven_demo_rejects_present_junk_identity(acct):
    # Present-but-junk login/connected is the empty/disconnected
    # account struct wearing trade_mode 0 — unknown, not demo.
    assert _is_proven_demo(acct) is False


def test_proven_demo_honest_and_legacy_shapes():
    assert _is_proven_demo(
        {"trade_mode": 0, "login": 123456}) is True
    assert _is_proven_demo(
        {"trade_mode": 0, "login": 123456,
         "connected": True}) is True
    # Absent identity is the pinned legacy seam (older fakes).
    assert _is_proven_demo({"trade_mode": 0}) is True
    assert _is_proven_demo({"trade_mode": 2, "login": 1}) is False


def _gated(feed_state, exec_state):
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = NS(paused=False, allow_live=False,
                    symbol="XAUUSD", magic=260101)
    runner._regime_pause = None
    runner.guards = NS(halted=False,
                       kill_switch_active=lambda: False)
    runner.feed = NS(account_state=lambda: feed_state)
    placed = []
    executor = NS(
        account_state=lambda: exec_state,
        place_order=lambda req: placed.append(req)
        or OrderResult(True, ticket=5001))
    res = runner._place_order_gated(executor, _req())
    return res, placed


@pytest.mark.parametrize("feed_state,exec_state", [
    ({"trade_mode": 0, "login": 0}, NS(trade_mode=0, login=123)),
    ({"trade_mode": 0, "connected": False},
     NS(trade_mode=0, login=123)),
    ({"trade_mode": 0, "login": 123}, NS(trade_mode=0, login=None)),
    ({"trade_mode": 0, "login": 123}, NS(trade_mode=0, login=0)),
    ({"trade_mode": 0, "login": 123},
     NS(trade_mode=0, login=123, connected=False)),
    ({"trade_mode": 0, "login": 123},
     AccountState(balance=100.0, equity=100.0, trade_mode=0)),
])
def test_send_gate_unknown_identity_never_places(feed_state,
                                                 exec_state):
    res, placed = _gated(feed_state, exec_state)
    assert res.ok is False and placed == []


def test_send_gate_honest_demo_places_once():
    res, placed = _gated(
        {"trade_mode": 0, "login": 123456},
        NS(trade_mode=0, login=123456, connected=True))
    assert res.ok is True and len(placed) == 1
    # server=None is AccountState's not-reported identity
    # (isolated/paper producers), not junk: demo still proves
    # on login+connected+mode (battery60 — every isolated
    # order refused).  Junk server text stays unknown.
    res, placed = _gated(
        {"trade_mode": 0, "login": 123456},
        NS(trade_mode=0, login=123456, connected=True,
           server=None))
    assert res.ok is True and len(placed) == 1
    res, placed = _gated(
        {"trade_mode": 0, "login": 123456},
        NS(trade_mode=0, login=123456, connected=True,
           server=123))
    assert res.ok is False and placed == []


def test_send_gate_flipping_account_refused():
    # Feed reads demo at the first refusal pass, real at the
    # second (immediately before dispatch): never placed.
    reads = iter([{"trade_mode": 0, "login": 123},
                  {"trade_mode": 2, "login": 123}])
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = NS(paused=False, allow_live=False,
                    symbol="XAUUSD", magic=260101)
    runner._regime_pause = None
    runner.guards = NS(halted=False,
                       kill_switch_active=lambda: False)
    runner.feed = NS(account_state=lambda: next(reads))
    placed = []
    executor = NS(
        account_state=lambda: NS(trade_mode=0, login=123),
        place_order=lambda req: placed.append(req)
        or OrderResult(True, ticket=1))
    res = runner._place_order_gated(executor, _req())
    assert res.ok is False and placed == []


# ------------------------------------------------ direct MT5 executor
class _LoginFake(FakeMT5):
    def __init__(self, login, **kw):
        super().__init__(**kw)
        self._login = login

    def account_info(self):
        info = super().account_info()
        info.login = self._login
        return info


@pytest.mark.parametrize("login", [0, None, "123456", -5, True])
def test_direct_executor_empty_account_never_sends(login):
    fake = _LoginFake(login, trade_mode=0)
    res = MT5Executor(fake).place_order(_req())
    assert res.ok is False and fake.sent == []


def test_direct_executor_unknown_account_refused_even_allow_live():
    fake = _LoginFake(0, trade_mode=2)
    res = MT5Executor(fake, allow_live=True).place_order(_req())
    assert res.ok is False and fake.sent == []


def test_direct_executor_account_state_demotes_empty_demo():
    fake = _LoginFake(0, trade_mode=0)
    assert MT5Executor(fake).account_state().trade_mode == -1
    fake = _LoginFake(123456, trade_mode=0)
    assert MT5Executor(fake).account_state().trade_mode == 0
    # Real modes stand as reported.
    fake = _LoginFake(0, trade_mode=2)
    assert MT5Executor(fake).account_state().trade_mode == 2


def test_account_state_explicit_demo_needs_identity():
    assert AccountState(
        balance=100.0, equity=100.0,
        trade_mode=0).trade_mode == -1
    assert AccountState(
        balance=100.0, equity=100.0, trade_mode=0,
        login=123456).trade_mode == 0
    assert AccountState(
        balance=100.0, equity=100.0, trade_mode=0, login=123456,
        connected=False).trade_mode == -1
    # Paper shape: absent mode stays absent.
    assert AccountState(
        balance=100.0, equity=100.0).trade_mode is None


# ------------------------------------------------ env authority parsing
def _cfg_from_env(monkeypatch, env):
    monkeypatch.setattr(os, "environ", dict(env))
    return MT5RunnerConfig.from_env()


@pytest.mark.parametrize("env", [
    {"GS_MT5_ALLOW_LIVE": "1", "gs_mt5_allow_live": "0"},
    {"GS_MT5_ALLOW_LIVE": "0", "gs_mt5_allow_live": "1"},
    {"GS_MT5_ALLOW_LIVE": " 1"}, {"GS_MT5_ALLOW_LIVE": "1 "},
    {"GS_MT5_ALLOW_LIVE": "\t1\n"},
    {"GS_MT5_ALLOW_LIVE": "1\u00a0"},
    {"GS_MT5_ALLOW_LIVE": "true"}, {"GS_MT5_ALLOW_LIVE": "01"},
    {"GS_MT5_ALLOW_LIVE": "\uff11"},
])
def test_env_allow_live_degenerate_never_arms(monkeypatch, env):
    # Conflicting case-variant duplicates are ambiguous authority
    # (safest stands); affixed/respelled values are not the exact
    # "1" the doctrine names.
    assert _cfg_from_env(monkeypatch, env).allow_live is False


def test_env_allow_live_exact_and_lone_case_variant(monkeypatch):
    assert _cfg_from_env(
        monkeypatch, {"GS_MT5_ALLOW_LIVE": "1"}).allow_live is True
    # Windows env names are case-insensitive and the .env loader
    # normalizes case: a lone lowercase spelling is the same var,
    # agreeing duplicates likewise (runner _env_lookup doctrine).
    assert _cfg_from_env(
        monkeypatch, {"gs_mt5_allow_live": "1"}).allow_live is True
    assert _cfg_from_env(
        monkeypatch,
        {"GS_MT5_ALLOW_LIVE": "1",
         "gs_mt5_allow_live": "1"}).allow_live is True


def test_dotenv_blank_duplicate_disarms_authority(
        monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GS_MT5_ALLOW_LIVE=1\nGS_MT5_ALLOW_LIVE=\n")
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    saved = dict(os.environ)
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            del os.environ[key]
    try:
        run_mt5._load_dotenv()
        assert os.environ.get("GS_MT5_ALLOW_LIVE") == "0"
    finally:
        os.environ.clear()
        os.environ.update(saved)


# ------------------------------------------------ legacy runner CLI
class _FakeLiveRunner:
    calls: list = []  # noqa: RUF012 - test recorder

    def __init__(self, cfg):
        self.cfg = cfg

    def run_live(self):
        type(self).calls.append("live")

    def run_bars(self, max_bars=None):
        type(self).calls.append("bars")
        return {}


@pytest.mark.parametrize("argv", [
    ["--liv"], ["--l"], ["--au"], ["--live", "--live"],
    ["--help", "--live"], ["--max-bars", "\u0661\u0660"],
    ["--max-bars", "1_0"], ["--balance", "nan"],
    ["--balance", "1_000"], ["--min-score", "inf"],
])
def test_runner_cli_degenerate_never_promotes(monkeypatch, argv):
    _FakeLiveRunner.calls = []
    monkeypatch.setattr(runner_mod, "LiveRunner", _FakeLiveRunner)
    monkeypatch.setattr(os, "environ", dict(os.environ))
    with pytest.raises(SystemExit) as exc:
        runner_mod.main(argv)
    assert exc.value.code == 2
    assert _FakeLiveRunner.calls == []


def test_runner_cli_honest_live_and_dry(monkeypatch):
    _FakeLiveRunner.calls = []
    monkeypatch.setattr(runner_mod, "LiveRunner", _FakeLiveRunner)
    monkeypatch.setattr(os, "environ", dict(os.environ))
    runner_mod.main(["--live"])
    assert _FakeLiveRunner.calls == ["live"]
    runner_mod.main([])
    assert _FakeLiveRunner.calls == ["live", "bars"]


# ------------------------------------------------ startup ping mode honesty
def _ping_text(mode):
    runner = MT5Runner.__new__(MT5Runner)
    sent = []
    runner.senders = [object()]
    runner._startup_ping_sent = False
    runner.cfg = NS(symbol="XAUUSD", execute_playbooks=(),
                    disabled_playbooks=(), paused=False,
                    poll_commands=False)
    runner._get_playbooks = list
    runner._executes = lambda name: False
    runner._send_alert = sent.append
    runner._send_startup_ping(
        {"trade_mode": mode, "equity": 100.0, "login": 123})
    return sent[0] if sent else ""


@pytest.mark.parametrize("mode,label", [
    (0, "(demo)"), (2, "(live)"), (False, "(mode=False)"),
    (0.0, "(mode=0.0)"), ("0", "(mode=0)"), (None, "(mode=None)"),
])
def test_startup_ping_mode_label_exact(mode, label):
    assert label in _ping_text(mode)


# ------------------------------------------------ composed rehearsal
def test_composed_no_degenerate_promotion(monkeypatch):
    # Persisted mode claim + conflicting env + empty-struct demo
    # feed + real executor: every leg refuses; nothing places.
    assert mc._clean(
        {"mode": "live", "paused": False})["paused"] is True
    cfg = _cfg_from_env(monkeypatch, {
        "GS_MT5_ALLOW_LIVE": "1", "gs_mt5_allow_live": "0"})
    assert cfg.allow_live is False
    assert cfg.max_positions == 3
    res, placed = _gated(
        {"trade_mode": 0, "login": 0},
        NS(trade_mode=2, login=123456))
    assert res.ok is False and placed == []
    fake = _LoginFake(0, trade_mode=0)
    assert MT5Executor(fake).place_order(_req()).ok is False
    assert fake.sent == []
    # Honest demo composed: places exactly once.
    res, placed = _gated(
        {"trade_mode": 0, "login": 123456, "connected": True},
        NS(trade_mode=0, login=123456, connected=True))
    assert res.ok is True and len(placed) == 1


def test_registry_and_invariants_unchanged():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_REGISTRY,
    )
    from goldenswing.execution.risk import RiskConfig
    assert len(PLAYBOOK_REGISTRY) == 139
    risk = RiskConfig()
    assert risk.max_drawdown_pct == 0.15
    assert risk.max_positions == 3
    assert risk.max_consecutive_losses == 6
    assert MT5RunnerConfig().allow_live is False
