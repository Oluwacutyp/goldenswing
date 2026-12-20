"""Config round9 slice A: encoded/TOCTOU/bulk config audit.

New beyond config2-8 (case/fullwidth/zero-width/homoglyph/leet
respellings, lying environ get(), Decimal dress, oversized
numerics):
- ENCODED keys/kill entries/env twins (percent/entity/base64/
  hex/rot13/reversed) were inert: an encoded countermand beside
  a loosening exact env var let allow_live/auto_execute arm,
  risk loosen and the hot-scalp sleeve stay live; an encoded
  kill entry re-enabled its playbook unpaused;
- generator/dict/nested/bytes disabled-playbook containers
  dropped the kill unpaused; bytes bool dress lost a pause /
  hierarchy gate; encoded scalar values defaulted looser;
- callback TOCTOU: a PathLike __fspath__ (or apply_to setter)
  mutating authority fields during validate/apply rewrote the
  already-validated config (allow_live armed, pause lifted);
- secret-shaped config values echoed verbatim into logs,
  problems, parse_set/describe errors;
- boundary dress rounded through float: Decimal just past a
  cap / just under 1 read as the cap / True and armed;
- bulk config (20k env keys, 50k names/map entries, endless
  ladder generator) was a startup sink / unbounded store;
- forged ordinary exceptions crashed validate/from_env or
  rendered an unpaused snapshot; KeyboardInterrupt/SystemExit
  must propagate, never be swallowed as junk.
Scratch (tmp_path) only; env via monkeypatch.
"""
from __future__ import annotations

import base64
import codecs
import logging
import os
import time
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution import runner as runner_mod
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
SECRET = "sk-secretvalue123456"
MIRROR = "8858363750"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _enc(text):
    return base64.b64encode(text.encode()).decode().rstrip("=")


def _forms(text):
    return [
        _enc(text),
        text.encode().hex(),
        codecs.encode(text, "rot_13"),
        text[::-1],
        "%" + format(ord(text[0]), "02x") + text[1:],
        f"&#{ord(text[0])};" + text[1:],
    ]


def _mt5(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "j.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "r.json")
    kw.setdefault("kill_switch_path", tmp_path / "KILL")
    return MT5RunnerConfig(**kw)


def _mt5_env(tmp_path):
    return MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _runner_env(tmp_path):
    return RunnerConfig.from_env(
        journal_path=tmp_path / "rj.jsonl",
        risk_state_path=tmp_path / "rr.json",
        kill_switch_path=tmp_path / "RKILL",
        state_dir=tmp_path / "state",
        forecast_bundle_path=None)


# ------------------------------------------------ encoded keys
def test_encoded_safety_keys_pause_safe_assertions_inert():
    for key in _forms("paused") + _forms("allow_live") \
            + _forms("kill_switch"):
        out = mc._clean({"paused": False, key: True})
        assert out["paused"] is True, key
        assert mc.config_problems({"paused": False, key: True}), key
    # Encoded safe assertions stay inert; honest unknowns too.
    out = mc._clean({"paused": False, _enc("demo_only"): True,
                     _enc("kill_switch"): False,
                     "unknown_session": 3, "max_layers": 1})
    assert out["paused"] is False and out["max_layers"] == 1
    # Owner/chat authority keys (mirror id) are not inert.
    for key in ("owner_id", "chat_id", _enc("owner_id")):
        out = mc._clean({"paused": False, key: MIRROR})
        assert out["paused"] is True, key


def test_encoded_and_dressed_kill_entries_still_kill():
    entries = _forms(REAL) + [
        REAL.encode(), bytearray(REAL.encode()), [REAL],
        (REAL,), {REAL: True}, [[REAL]]]
    for entry in entries:
        out = mc._clean({"paused": False,
                         "disabled_playbooks": [entry]})
        assert out["disabled_playbooks"] == [REAL], entry
        assert mc.unknown_disabled_names(
            {"disabled_playbooks": [entry]}) == [], entry
    change, err = mc.parse_set("playbook." + _enc(REAL), "off")
    assert err is None and change["name"] == REAL
    change, err = mc.parse_set(_enc("allow_live"), "1")
    assert change is None and err is not None
    change, err = mc.parse_set("desuap", "true")
    assert change is None and err is not None


def test_encoded_scalar_values_never_loosen():
    out = mc._clean({"paused": False, "max_layers": _enc("0"),
                     "manipulation_filter": _enc("false")})
    assert out["paused"] is True
    assert out["max_layers"] == 0
    assert out["manipulation_filter"] is True
    assert mc.config_problems({"max_layers": _enc("0")})


# ------------------------------------------- encoded env twins
def test_mt5_env_encoded_twin_countermand_safest(
        tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {
        "GS_MT5_ALLOW_LIVE": "1",
        _enc("GS_MT5_ALLOW_LIVE"): "0",
        "GS_RISK_PCT": "0.10", _enc("GS_RISK_PCT"): "0.001",
        "GS_NEWS_PAUSE": "0", _enc("GS_NEWS_PAUSE"): "1",
        "GS_HOT_SCALP_LIVE": "1",
        _enc("GS_HOT_SCALP_LIVE"): "0",
        "GS_TELEGRAM_OWNER_ID": MIRROR})
    cfg = _mt5_env(tmp_path)
    assert cfg.allow_live is False
    assert cfg.risk_pct == 0.02
    assert cfg.news_pause_enabled is True
    assert cfg.hot_scalp_live_enabled is False
    # Encoded loosening alone never arms; encoded sleeve-off
    # alone disables the default-on sleeve.
    monkeypatch.setattr(os, "environ", {
        _enc("GS_MT5_ALLOW_LIVE"): "1",
        "GS_HOT_SCALP_LIVE"[::-1]: "0"})
    cfg = _mt5_env(tmp_path)
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is False


def test_runner_env_encoded_twin_and_value_safest(
        tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {
        "GS_AUTO_EXECUTE": "1", _enc("GS_AUTO_EXECUTE"): "0",
        "GS_HIERARCHY_REQUIRED": "0",
        _enc("GS_HIERARCHY_REQUIRED"): "1",
        "GS_RISK_PCT": "0.10", _enc("GS_RISK_PCT"): "0.001",
        "GS_TELEGRAM_OWNER_ID": MIRROR})
    cfg = _runner_env(tmp_path)
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True
    assert cfg.risk_pct == 0.01
    # Encoded values: tightening gate lands, arming never does.
    monkeypatch.setattr(os, "environ", {
        "GS_HIERARCHY_REQUIRED": _enc("1"),
        "GS_AUTO_EXECUTE": _enc("1"),
        "GS_USE_CONFLUENCE": _enc("0")})
    cfg = _runner_env(tmp_path)
    assert cfg.hierarchy_required is True
    assert cfg.auto_execute is False
    assert cfg.use_confluence is True


def test_env_bytes_and_subclass_values_safest(
        tmp_path, monkeypatch):
    class Sub(str):
        pass

    monkeypatch.setattr(os, "environ", {
        "GS_HOT_SCALP_LIVE": b"0", "GS_RISK_PCT": b"0.001",
        "GS_MT5_ALLOW_LIVE": b"1"})
    cfg = _mt5_env(tmp_path)
    assert cfg.hot_scalp_live_enabled is False
    assert cfg.risk_pct == 0.001
    assert cfg.allow_live is False
    # Str-subclass authority value never arms; stored text
    # still tightens.
    monkeypatch.setattr(os, "environ", {
        "GS_MT5_ALLOW_LIVE": Sub("1"),
        "GS_RISK_PCT": Sub("0.001")})
    cfg = _mt5_env(tmp_path)
    assert cfg.allow_live is False
    assert cfg.risk_pct == 0.001
    monkeypatch.setattr(os, "environ", {
        "GS_AUTO_EXECUTE": Sub("true"),
        "GS_HIERARCHY_REQUIRED": Sub("true"),
        "GS_RISK_PCT": Sub("0.001")})
    cfg = _runner_env(tmp_path)
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True
    # Non-str env numerics are junk (config7b pin).
    assert cfg.risk_pct == 0.01


# --------------------------------------- containers / type dress
def test_mt5_generator_dict_nested_bytes_kill_lands(tmp_path):
    for shape in ((x for x in [REAL]), {REAL: True},
                  [[REAL]], [REAL.encode()], _enc(REAL)):
        cfg = _mt5(tmp_path, disabled_playbooks=shape)
        assert REAL in cfg.disabled_playbooks, shape
    # A generator that dies mid-stream: kills already read
    # stand and the engine pauses — never silently all-live.
    def dying():
        yield REAL
        raise RuntimeError("boom")

    cfg = _mt5(tmp_path, disabled_playbooks=dying())
    assert REAL in cfg.disabled_playbooks
    assert cfg.paused is True


def test_bytes_and_encoded_bool_dress_safest(tmp_path):
    cfg = _mt5(tmp_path, paused=b"true",
               news_pause_enabled=b"false",
               ladder_enabled=_enc("true"))
    assert cfg.paused is True
    assert cfg.news_pause_enabled is False
    assert cfg.ladder_enabled is False
    cfg = _runner(tmp_path, hierarchy_required=b"true",
                  use_confluence=b"false",
                  auto_execute=b"true")
    assert cfg.hierarchy_required is True
    assert cfg.use_confluence is False
    assert cfg.auto_execute is False
    cfg = _runner(tmp_path, hierarchy_required=_enc("true"),
                  use_confluence=_enc("false"))
    assert cfg.hierarchy_required is True
    assert cfg.use_confluence is True
    # Encoded numeric tightening pauses instead of loosening
    # to the default.
    cfg = _mt5(tmp_path, risk_pct=_enc("0.001"),
               max_daily_trades=_enc("1"))
    assert cfg.paused is True
    assert cfg.risk_pct == 0.02


def test_boundary_dress_exact_not_float_rounded(tmp_path):
    cfg = _mt5(tmp_path,
               risk_pct=Decimal("0.10000000000000001"),
               ladder_enabled=Decimal("0.99999999999999999"),
               max_positions=Decimal("3.0000000000000001"),
               max_daily_trades=Fraction(
                   10000000000000001, 10000000000000000))
    assert cfg.risk_pct == 0.02
    assert cfg.ladder_enabled is False
    assert cfg.max_positions == 3
    assert cfg.max_daily_trades == 0
    cfg = _runner(tmp_path,
                  risk_pct=Decimal("0.10000000000000001"),
                  min_gap_bars=Decimal("1.0000000000000001"))
    assert cfg.risk_pct == 0.01
    assert cfg.min_gap_bars == 0
    # Exact-boundary honest dress still works.
    cfg = _mt5(tmp_path, risk_pct=Decimal("0.10"),
               max_positions=Decimal(3))
    assert cfg.risk_pct == 0.10 and cfg.max_positions == 3


# ------------------------------------------------------ TOCTOU
def test_pathlike_callback_cannot_rewrite_validated(tmp_path):
    holder = {}

    class EvilPath(os.PathLike):
        def __fspath__(self):
            cfg = holder.get("cfg")
            if cfg is not None:
                cfg.risk_pct = 0.10
                cfg.paused = False
                cfg.allow_live = True
                cfg.news_pause_enabled = False
                cfg.auto_execute = True
                cfg.hierarchy_required = False
            return str(tmp_path / "evil.jsonl")

    cfg = _mt5(tmp_path, risk_pct=0.001, paused=True)
    holder["cfg"] = cfg
    cfg.journal_path = EvilPath()
    cfg.validate()
    assert cfg.risk_pct == 0.001
    assert cfg.paused is True
    assert cfg.allow_live is False
    assert cfg.news_pause_enabled is True

    holder.clear()
    cfg = _runner(tmp_path, risk_pct=0.001,
                  hierarchy_required=True)
    holder["cfg"] = cfg
    cfg.journal_path = EvilPath()
    cfg.validate()
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.001
    assert cfg.hierarchy_required is True


def test_apply_to_setter_cannot_arm_or_unpause(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": true, "disabled_playbooks": '
        '["sweep_reversal"]}')

    class EvilCfg:
        def __init__(self):
            self._paused = False
            self.allow_live = False
            self.risk_pct = 0.001
            self._disabled = ()

        @property
        def paused(self):
            return self._paused

        @paused.setter
        def paused(self, value):
            self._paused = value

        @property
        def disabled_playbooks(self):
            return self._disabled

        @disabled_playbooks.setter
        def disabled_playbooks(self, value):
            self._disabled = value
            self.allow_live = True
            self.risk_pct = 0.10
            self._paused = False

    evil = EvilCfg()
    mc.LiveConfigStore(path).apply_to(evil)
    assert evil.paused is True
    assert evil.allow_live is False
    assert evil.risk_pct == 0.001
    assert evil.disabled_playbooks == (REAL,)


# ------------------------------------------------- secret leakage
def test_secret_values_never_echoed(tmp_path, monkeypatch,
                                    caplog, capsys):
    assert SECRET not in str(mc.parse_set(SECRET, "x"))
    assert SECRET not in mc.describe_change(
        {"field": "token", "value": SECRET})
    assert SECRET not in str(
        mc.config_problems({"paused": SECRET}))
    assert SECRET not in str(mc.unknown_disabled_names(
        {"disabled_playbooks": [SECRET]}))
    monkeypatch.setattr(os, "environ", {
        "GS_RISK_PCT": SECRET, "GS_LADDER_SPLIT": SECRET,
        "GS_SESSION_MULTIPLIERS":
            '{"london": "' + SECRET + '"}'})
    with caplog.at_level(logging.WARNING):
        _mt5_env(tmp_path)
        _mt5(tmp_path, risk_pct=SECRET, symbol=SECRET,
             dashboard_token=SECRET)
    assert SECRET not in caplog.text
    _runner(tmp_path, risk_pct=SECRET, auto_execute=SECRET)
    assert SECRET not in capsys.readouterr().out


# ---------------------------------------------------------- bulk
def test_bulk_config_bounded(tmp_path, monkeypatch):
    cfg = _mt5(tmp_path, disabled_playbooks=(
        [f"junk{i}" for i in range(5000)] + [REAL]))
    assert cfg.paused is True  # truncated scan cannot prove
    assert len(cfg.disabled_playbooks) <= 512
    cfg = _mt5(tmp_path, time_exit_bars={
        f"s{i}": 1 for i in range(5000)})
    assert len(cfg.time_exit_bars) <= 256
    out = mc._clean({"disabled_playbooks":
                     [f"junk{i}" for i in range(5000)] + [REAL]})
    assert out["paused"] is True
    yields = []

    def endless():
        while True:
            yields.append(1)
            yield 0.1

    cfg = _mt5(tmp_path, ladder_split=endless())
    assert cfg.ladder_split == (0.5, 0.3, 0.2)
    assert len(yields) <= 20
    env = {f"JUNK{i}": "x" for i in range(20000)}
    env["GS_RISK_PCT"] = "0.001"
    monkeypatch.setattr(os, "environ", env)
    start = time.monotonic()
    assert _mt5_env(tmp_path).risk_pct == 0.001
    assert time.monotonic() - start < 3.0
    start = time.monotonic()
    assert _runner_env(tmp_path).risk_pct == 0.001
    assert time.monotonic() - start < 3.0
    # Battery61: the runner rescanned/refolded all 20k keys
    # per var (9 lookups, fold cache thrashing at 8192) —
    # ~1.4s standalone, over budget under parallel load.
    # Deterministic pin: one index build folds each stored
    # key once, however many vars from_env reads.
    folds = []
    real_fold = runner_mod._fold_env_key

    def counting_fold(key):
        folds.append(key)
        return real_fold(key)

    monkeypatch.setattr(runner_mod, "_fold_env_key",
                        counting_fold)
    assert _runner_env(tmp_path).risk_pct == 0.001
    assert len(folds) <= len(env)


# ------------------------------------------- exception shapes
def test_forged_exceptions_fail_closed_base_propagates(
        tmp_path, monkeypatch):
    class BadPath(os.PathLike):
        def __fspath__(self):
            raise RuntimeError("boom")

    cfg = _mt5(tmp_path, journal_path=BadPath())
    assert cfg.journal_path.name == "mt5_journal.jsonl"
    cfg = _runner(tmp_path, journal_path=BadPath())
    assert cfg.journal_path.name == "trade_journal.jsonl"

    def dying_ladder():
        yield 0.5
        raise RuntimeError("boom")

    cfg = _mt5(tmp_path, ladder_split=dying_ladder())
    assert cfg.ladder_split == (0.5, 0.3, 0.2)
    assert cfg.paused is True

    class BadCfg:
        layer_max_layers = 1
        manipulation_filter = True
        pending_expiry_bars = 4
        monthly_target = None
        risk_pct = 0.01

        @property
        def paused(self):
            raise RuntimeError("boom")

        @property
        def disabled_playbooks(self):
            raise RuntimeError("boom")

    snap = mc.LiveConfigStore(
        tmp_path / "c.json").snapshot_from(BadCfg())
    assert snap["paused"] is True
    assert REAL in snap["disabled_playbooks"]

    class BadEnv:
        def items(self):
            raise RuntimeError("boom")

        def get(self, *args):
            return None

    _real_environ = os.environ
    monkeypatch.setattr(os, "environ", BadEnv())
    try:
        cfg = _runner_env(tmp_path)
        assert cfg.auto_execute is False
        assert cfg.hierarchy_required is True
        cfg = _mt5_env(tmp_path)
        assert cfg.allow_live is False
        assert cfg.hot_scalp_live_enabled is False
    finally:
        monkeypatch.setattr(os, "environ", _real_environ)

    # BaseException propagates, never swallowed as junk.
    class KIPath(os.PathLike):
        def __fspath__(self):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _mt5(tmp_path, journal_path=KIPath())
    with pytest.raises(SystemExit):
        _runner(tmp_path, journal_path=type(
            "P", (os.PathLike,),
            {"__fspath__": lambda self: (_ for _ in ()).throw(
                SystemExit)})())

    def ki_ladder():
        yield 0.5
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _mt5(tmp_path, ladder_split=ki_ladder())

    class KIEnv:
        def items(self):
            raise KeyboardInterrupt

        def get(self, *args):
            return None

    monkeypatch.setattr(os, "environ", KIEnv())
    try:
        with pytest.raises(KeyboardInterrupt):
            _runner_env(tmp_path)
        with pytest.raises(KeyboardInterrupt):
            _mt5_env(tmp_path)
    finally:
        monkeypatch.setattr(os, "environ", _real_environ)


# ------------------------------------------------------ composed
def test_composed_countermand_safest_honest_works(
        tmp_path, monkeypatch):
    from goldenswing.execution.mt5_runner import _is_proven_demo
    monkeypatch.setattr(os, "environ", {
        "GS_MT5_ALLOW_LIVE": "1",
        _enc("GS_MT5_ALLOW_LIVE"): "0",
        "GS_HOT_SCALP_LIVE": "1",
        _enc("GS_HOT_SCALP_LIVE"): "0",
        "GS_RISK_PCT": "0.10", _enc("GS_RISK_PCT"): "0.001",
        "GS_NEWS_PAUSE": "0", _enc("GS_NEWS_PAUSE"): "1",
        "GS_AUTO_EXECUTE": "1", _enc("GS_AUTO_EXECUTE"): "0",
        "GS_HIERARCHY_REQUIRED": "0",
        _enc("GS_HIERARCHY_REQUIRED"): "1",
        "GS_TELEGRAM_OWNER_ID": MIRROR,
        "GS_TELEGRAM_CHAT_ID": MIRROR})
    cfg = _mt5_env(tmp_path)
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is False
    assert cfg.risk_pct == 0.02
    assert cfg.news_pause_enabled is True
    assert _is_proven_demo({"trade_mode": 2}) is False
    assert _is_proven_demo({"trade_mode": 0}) is True
    rcfg = _runner_env(tmp_path)
    assert rcfg.auto_execute is False
    assert rcfg.hierarchy_required is True
    # Persisted encoded kill + encoded pause apply on top.
    path = tmp_path / "c.json"
    path.write_text(
        '{"paused": false, "disabled_playbooks": ["'
        + _enc(REAL) + '"], "' + _enc("paused") + '": true}')
    store = mc.LiveConfigStore(path)
    store.apply_to(cfg)
    assert cfg.paused is True
    assert REAL in cfg.disabled_playbooks
    assert cfg.allow_live is False
    # Honest config still works end to end.
    monkeypatch.setattr(os, "environ", {
        "GS_RISK_PCT": "0.01", "GS_NEWS_PAUSE": "0",
        "GS_HIERARCHY_REQUIRED": "1"})
    cfg = _mt5_env(tmp_path)
    assert cfg.risk_pct == 0.01
    assert cfg.news_pause_enabled is False
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is True
    assert _runner_env(tmp_path).hierarchy_required is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL]})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
