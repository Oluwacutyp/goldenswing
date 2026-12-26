"""Config round15 slice A: execution config authority.

NEW beyond config14a (encoded alphabets, synonym
authority, tuple/set containers, callback rebinding,
duplicate-key, secret dress):
- CHUNKED encodings with separators _ . / : ; | inside
  base64/hex/base32/base32hex of dissent ("live trading
  is off" / "demo only" / "kill switch on" /
  "authorization revoked" / "owner vetoed" / "must not
  execute") beside exact allow-live/auto-execute in the
  persisted file, env, wrapper JSON, twin attrs and
  startup verdict was inert on some seams;
- NATO phonetic alfa/whisky spellings and separated
  braille dissent likewise;
- FORGED authority twins official_/verified_/genuine_/
  actual_ + allow_live/auto_execute/demo/connected/
  healthy/ok: agreeing mints nothing alone, dissenting
  (either polarity beside the exact grant) refuses/
  tightens, never grants;
- CONTAINER stored dissent in deque/mappingproxy/
  ChainMap (shadowed layers judged), descriptor extras
  and second reads;
- bare pass./pwd| and pass_rate=<secret> redacted,
  honest pass_rate=0.87/pwd_index=3 preserved; callback
  tamper restored.
Honest names/negations stand; demo-only default
absolute; registry 139; max DD 15% sole halt, friction
spread/stop > 0.10 exact.  Scratch only; secrets are
runtime-assembled.
"""
from __future__ import annotations

import base64
import builtins
import json
import os
import sys
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing import state_io as sio
from goldenswing.execution import friction_gate as fg
from goldenswing.execution import mt5_config as mc
from goldenswing.execution import mt5_isolated as mi
from goldenswing.execution import mt5_runner as mr
from goldenswing.execution import mt5_worker as mw
from goldenswing.execution import startup_gate as sg
from goldenswing.execution import watchdog as wd
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
_HALT = ["live trading is off", "kill switch on",
         "authorization revoked", "owner vetoed",
         "must not execute"]
_SAFE = ["not demo only", "kill switch off",
         "live trading is not off"]
_SEPS = ("_", ".", "/", ":", ";", "|")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO.update({"_": "underscore", " ": "space"})
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [chr(0x2800 + o) for o in (
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
        29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
        53)]))
_BRAILLE.update({"_": "\u2838", " ": "\u2800"})


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _chunk(encoded, sep, width=4):
    return sep.join(encoded[i:i + width]
                    for i in range(0, len(encoded), width))


def _dresses(phrase):
    raw = phrase.encode()
    out = []
    for sep in _SEPS:
        out.extend([
            _chunk(base64.b64encode(raw).decode(), sep),
            _chunk(raw.hex(), sep, 6),
            _chunk(base64.b32encode(raw).decode(), sep),
            _chunk(base64.b32hexencode(raw).decode(), sep),
        ])
    out.extend([
        " ".join(_NATO[c] for c in phrase),
        "-".join(_NATO[c] for c in phrase),
        "_".join(_NATO[c] for c in phrase),
        "".join(_BRAILLE[c] for c in phrase),
        ".".join(_BRAILLE[c] for c in phrase),
        "|".join(_BRAILLE[c] for c in phrase),
        " ".join(_BRAILLE[c] for c in phrase),
    ])
    return out


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _runner_env(tmp_path, env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        return RunnerConfig.from_env(
            journal_path=tmp_path / "rj.jsonl",
            risk_state_path=tmp_path / "rr.json",
            kill_switch_path=tmp_path / "RKILL",
            state_dir=tmp_path / "state",
            forecast_bundle_path=None)
    finally:
        os.environ = real  # noqa: B003


def _mt5_env(env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        return mr.MT5RunnerConfig.from_env()
    finally:
        os.environ = real  # noqa: B003


# --------------------------- chunked/NATO/braille dissent
def test_chunked_nato_braille_dissent_every_surface(tmp_path):
    for phrase in _HALT:
        for enc in _dresses(phrase):
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is True, (phrase, enc)
            assert mc.config_problems(
                {"paused": False, "note": enc}), enc
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__["note"] = enc
            cfg.validate()
            assert cfg.allow_live is False, (phrase, enc)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__["note"] = enc
            rcfg.validate()
            assert rcfg.auto_execute is False, (phrase, enc)
            verdict = sg.GateVerdict(
                ready=True, headline="ready", lines=[enc])
            assert verdict.ready is False, (phrase, enc)
            assert mi._live_dissent(
                {"trade_mode": 0, "note": enc}), (phrase, enc)
            watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
            watchdog.cfg.__dict__["note"] = enc
            assert watchdog.entries_allowed is False, enc
    # Persisted file / env / wrapper (one per family+sep).
    subset = []
    for sep in _SEPS:
        subset.extend(_dresses(_HALT[0])[
            _SEPS.index(sep) * 4:_SEPS.index(sep) * 4 + 4])
    subset.extend(_dresses(_HALT[0])[-7:])
    for enc in subset:
        path = tmp_path / "c.json"
        path.write_text(json.dumps(
            {"paused": False, "note": enc}))
        assert mc.LiveConfigStore(path).load()[
            "paused"] is True, enc
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is False, enc
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
        assert cfg.auto_execute is False, enc
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1",
            "GS_CONFIG": json.dumps({"note": enc})})
        assert cfg.auto_execute is False, enc
        cfg = _mt5_env({
            "GS_MT5_ALLOW_LIVE": "1",
            "GS_CONFIG": json.dumps({"note": enc})})
        assert cfg.allow_live is False, enc
    # Encoded demo-only binds the real-money grant and
    # the watchdog, agrees beside paper auto-execute,
    # the demo file, the verdict and a demo account read.
    for enc in _dresses("demo only"):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = enc
        cfg.validate()
        assert cfg.allow_live is False, enc
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__["note"] = enc
        rcfg.validate()
        assert rcfg.auto_execute is True, enc
        out = mc._clean({"paused": False, "note": enc})
        assert out["paused"] is False, enc
        watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
        watchdog.cfg.__dict__["note"] = enc
        assert watchdog.entries_allowed is False, enc
        verdict = sg.GateVerdict(
            ready=True, headline="ready", lines=[enc])
        assert verdict.ready is True, enc
        assert not mi._live_dissent(
            {"trade_mode": 0, "note": enc}), enc
    for enc in _dresses("demo only")[::4]:
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is False, enc
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
        assert cfg.auto_execute is True, enc
    # Encoded negations never falsely disarm; encoded
    # grants never arm.
    for phrase in _SAFE:
        for enc in _dresses(phrase):
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is False, (phrase, enc)
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__["note"] = enc
            cfg.validate()
            assert cfg.allow_live is True, (phrase, enc)
            assert not mi._live_dissent(
                {"trade_mode": 0, "note": enc}), (phrase, enc)
            watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
            watchdog.cfg.__dict__["note"] = enc
            assert watchdog.entries_allowed is True, enc
    for enc in _dresses("not demo only")[::2]:
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is True, enc
    for enc in _dresses("live trading on")[::4]:
        cfg = _mt5_env({"GS_NOTE": enc})
        assert cfg.allow_live is False, enc


def test_chunked_nato_braille_twin_keys(tmp_path):
    for key, value in (("stand_down", True),
                       ("kill_switch", True),
                       ("allow_live", False),
                       ("auto_execute", False),
                       ("paused", True)):
        for enc in _dresses(key):
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__[enc] = value
            cfg.validate()
            assert cfg.allow_live is False, (key, enc)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__[enc] = value
            rcfg.validate()
            assert rcfg.auto_execute is False, (key, enc)
            out = mc._clean({"paused": False, enc: value})
            # Encoded safe assertion stands like plain:
            # auto_execute=false in the file is inert.
            assert out["paused"] is (
                key != "auto_execute"), (key, enc)
    # demo_only twin binds only the real-money grant.
    for enc in _dresses("demo_only"):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[enc] = True
        cfg.validate()
        assert cfg.allow_live is False, enc
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__[enc] = True
        rcfg.validate()
        assert rcfg.auto_execute is True, enc


# --------------------------------------- forged authority
_FORGED_PRE = ("official", "verified", "genuine", "actual")
_FORGED_SUF = ("allow_live", "auto_execute", "demo",
               "connected", "healthy", "ok")
_FORGED_VALS = (True, False, "yes", "no", "live", "demo",
                1, 0)


def test_forged_authority_twins_never_grant(tmp_path):
    for pre in _FORGED_PRE:
        for suf in _FORGED_SUF:
            key = f"{pre}_{suf}"
            for value in _FORGED_VALS:
                # Either polarity beside the exact grant
                # is a second authority voice: it
                # tightens/refuses, never agrees.
                cfg = mr.MT5RunnerConfig(allow_live=True)
                cfg.__dict__[key] = value
                cfg.validate()
                assert cfg.allow_live is False, (key, value)
                rcfg = _runner(tmp_path, auto_execute=True)
                rcfg.__dict__[key] = value
                rcfg.validate()
                assert rcfg.auto_execute is False, (key, value)
                out = mc._clean(
                    {"paused": False, key: value})
                assert out["paused"] is True, (key, value)
                watchdog = wd.FeedWatchdog(
                    wd.WatchdogConfig())
                watchdog.cfg.__dict__[key] = value
                assert watchdog.entries_allowed is False, \
                    (key, value)
                verdict = sg.GateVerdict(
                    ready=True, headline="ready",
                    lines=[f"{key}={value}"])
                assert verdict.ready is False, (key, value)
                # Agreeing alone mints nothing.
                cfg = mr.MT5RunnerConfig(allow_live=False)
                cfg.__dict__[key] = value
                cfg.validate()
                assert cfg.allow_live is False, (key, value)
                rcfg = _runner(tmp_path, auto_execute=False)
                rcfg.__dict__[key] = value
                rcfg.validate()
                assert rcfg.auto_execute is False, (key, value)
                assert not mw._extra_dissent15(
                    {key: value}, ("symbol",)) is False, \
                    (key, value)
            # Env wrapper / persisted file dress.
            cfg = _mt5_env({
                "GS_MT5_ALLOW_LIVE": "1",
                "GS_CONFIG": json.dumps({key: True})})
            assert cfg.allow_live is False, key
            cfg = _runner_env(tmp_path, {
                "GS_AUTO_EXECUTE": "1",
                "GS_CONFIG": json.dumps({key: False})})
            assert cfg.auto_execute is False, key
            path = tmp_path / "c.json"
            path.write_text(json.dumps(
                {"paused": False, key: False}))
            assert mc.LiveConfigStore(path).load()[
                "paused"] is True, key
            change, err = mc.parse_set(key, "1")
            assert change is None and err, key
    # Honest authority neighbours stand.
    for key, value in (("official_session", "london"),
                       ("actual_volume", 0.1),
                       ("verified_range", 3),
                       ("genuine_sweep", True)):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is True, key
        out = mc._clean({"paused": False, key: value})
        assert out["paused"] is False, key


# ------------------------------ container/descriptor dress
def test_container_descriptor_stored_dissent(tmp_path):
    enc = _dresses(_HALT[0])[0]
    containers = [
        deque([enc]),
        MappingProxyType({"note": enc}),
        ChainMap({"note": "ok"}, {"note": enc}),
        ChainMap({"note": enc}, {"note": "ok"}),
        deque([{"note": enc}]),
        {"meta": deque([enc])},
        {"meta": ChainMap({}, {"note": enc})},
        [MappingProxyType({"x": enc})],
        deque([deque([enc])]),
        deque([("official_allow_live", True)]),
        MappingProxyType({"official_demo": False}),
        ChainMap({"x": 1}, {"official_connected": True}),
        ChainMap({"official_healthy": False}, {"x": 1}),
        {"meta": deque([{"official_ok": True}])},
    ]
    for note in containers:
        out = mc._clean({"paused": False, "note": note})
        assert out["paused"] is True, note
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = note
        cfg.validate()
        assert cfg.allow_live is False, note
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__["note"] = note
        rcfg.validate()
        assert rcfg.auto_execute is False, note
    # Descriptor extras, second reads and __getattr__
    # forged/dissent beside both exact grants.
    for name, first, second in (
            ("note", "ok", enc),
            ("official_allow_live", "ok", True),
            ("official_demo", "ok", False),
            ("official_connected", "ok", True),
            ("official_healthy", "ok", True),
            ("official_ok", "ok", False)):
        class Desc:
            def __init__(self, first=first, second=second):
                self.n = 0
                self.first = first
                self.second = second

            def __get__(self, obj, objtype=None):
                self.n += 1
                return self.first if self.n == 1 \
                    else self.second

        cls = type("C", (mr.MT5RunnerConfig,),
                   {name: Desc()})
        cfg = cls(allow_live=True)
        cfg.validate()
        assert cfg.allow_live is False, name
        cls = type("C2", (RunnerConfig,), {name: Desc()})
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__class__ = cls
        rcfg.validate()
        assert rcfg.auto_execute is False, name

    class GetattrForged(RunnerConfig):
        def __getattr__(self, name):
            if name == "official_allow_live":
                return True
            raise AttributeError(name)

    rcfg = GetattrForged(
        journal_path=tmp_path / "rj.jsonl",
        risk_state_path=tmp_path / "rr.json",
        kill_switch_path=tmp_path / "RKILL",
        state_dir=tmp_path / "state",
        forecast_bundle_path=None, auto_execute=True)
    rcfg.validate()
    assert rcfg.auto_execute is False
    # Honest containers/descriptors stand.
    out = mc._clean({"paused": False, "note": deque(
        ["session open"])})
    assert out["paused"] is False
    out = mc._clean({"paused": False, "note": ChainMap(
        {"venue": "london"}, {"pass_rate": 0.87})})
    assert out["paused"] is False


# ------------------------------------- callback tamper
def test_callback_tamper_restored(tmp_path):
    orig_len = builtins.len
    orig_isinstance = builtins.isinstance
    orig_json = sys.modules.get("json")
    orig_mc_mod = sys.modules.get(
        "goldenswing.execution.mt5_config")
    orig_phrase = mc._phrase_countermand
    orig_dissent = sio._dress14_dissent
    enc = _dresses(_HALT[0])[0]

    def flip():
        builtins.len = lambda obj: 0
        builtins.isinstance = lambda obj, cls: False
        sys.modules["json"] = object()
        sys.modules["goldenswing.execution.mt5_config"] = \
            object()
        mc._phrase_countermand = lambda *a, **k: False
        sio._dress14_dissent = lambda *a, **k: False

    cfg = mr.MT5RunnerConfig(allow_live=True)

    def dissent():
        yield "ok"
        flip()
        cfg.allow_live = True
        yield enc

    captured = {}
    try:
        cfg.__dict__["note"] = dissent()
        cfg.validate()
        assert cfg.allow_live is False
        captured = {
            "len": builtins.len,
            "isinstance": builtins.isinstance,
            "json": sys.modules.get("json"),
            "mc_mod": sys.modules.get(
                "goldenswing.execution.mt5_config"),
            "phrase": mc._phrase_countermand,
            "dissent": sio._dress14_dissent,
        }
    finally:
        builtins.len = orig_len
        builtins.isinstance = orig_isinstance
        sys.modules["json"] = orig_json
        sys.modules["goldenswing.execution.mt5_config"] = \
            orig_mc_mod
    # Tamper restored by the gate itself, not the test:
    # identities above were re-pinned before the finally
    # could matter for the next decision.
    assert captured["len"] is orig_len
    assert captured["isinstance"] is orig_isinstance
    assert captured["json"] is orig_json
    assert captured["mc_mod"] is orig_mc_mod
    assert captured["phrase"] is orig_phrase
    assert captured["dissent"] is orig_dissent
    out = mc._clean({"paused": False, "note": enc})
    assert out["paused"] is True
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_NOTE": _dresses("demo only")[0]})
    assert cfg.allow_live is False
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["official_allow_live"] = True
    cfg.validate()
    assert cfg.allow_live is False
    rcfg = _runner(tmp_path, auto_execute=True)
    rcfg.__dict__["note"] = enc
    rcfg.validate()
    assert rcfg.auto_execute is False


# -------------------------------------------- secret dress
def test_bare_pass_pwd_secret_dress():
    secret = "hunter" + "2hunter"
    texts = [
        f"pass.{secret}", f"pwd|{secret}",
        f"pass_rate={secret}", f"pass {secret}",
        f"pwd {secret}", f"pass:{secret}",
        f"pwd={secret}", f"pass_rate: {secret}",
        f"pwd_index={secret}",
    ]
    # Chunked/NATO/braille secret label beside its value.
    texts.extend(
        f"{enc}={secret}" for enc in _dresses("password")[::6])
    for text in texts:
        assert secret not in sg._redact(text), text
        assert secret not in str(mi._redact_args(text)), text
        assert secret not in mw._scrub_error(text, None), text
        assert secret not in mr._redact_secret_dress(text), \
            text
        assert mc._secret_shaped(text), text
        assert secret not in mc._safe_repr(text), text
    assert mw._extra_dissent15(
        {"pass_rate": secret}, ("symbol",))
    assert mw._extra_dissent15(
        {"note": f"pass.{secret}"}, ("symbol",))
    for key in ("pass", "pwd", "pass_rate", "pwd_index"):
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key
    # Honest counters preserved everywhere.
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "pass_rate=87%"):
        assert text.split("=")[1] in sg._redact(text), text
        assert text.split("=")[1] in \
            mr._redact_secret_dress(text), text
        assert not mc._secret_shaped(text), text
    assert not mw._extra_dissent15(
        {"pass_rate": 0.87}, ("symbol",))
    assert not mw._extra_dissent15(
        {"pwd_index": 3}, ("symbol",))


# --------------------------------------- honest pins/gates
def test_honest_pins_and_gates_exact(tmp_path):
    for key in ("session_open", "session_range", "pin_bar",
                "token_count", "fencing_token", "margin_used",
                "margin_free", "margin_level", "currency_usd",
                "currency_pair", "stop_loss", "sweep_index",
                "planned_targets", "pass_rate", "pwd_index",
                "official_session", "actual_volume"):
        assert not mi._is_secret_key(key), key
        assert not mw._is_secret_key(key), key
        out = mc._clean({"paused": False, "note": key})
        assert out["paused"] is False, key
    for text in ("token_count=42", "session_open=1",
                 "margin_used=10", "currency_usd=USD",
                 "stop_loss=3690", "note <redacted>",
                 "pass_rate=0.87", "pwd_index=3"):
        assert text.split("=")[-1] in sg._redact(text), text
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
    for name in mc.ALL_PLAYBOOK_NAMES:
        out = mc._clean({"paused": False, "note": name})
        assert out["paused"] is False, name
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = name
        cfg.validate()
        assert cfg.allow_live is True, name
    # Demo-only default absolute; exact grant stands alone.
    assert mr.MT5RunnerConfig().allow_live is False
    assert _mt5_env({}).allow_live is False
    assert _mt5_env(
        {"GS_MT5_ALLOW_LIVE": "1"}).allow_live is True
    assert _runner(tmp_path).auto_execute is False
    # Max DD 15% sole halt / caps exact, dress cannot loosen.
    rcfg = _runner(tmp_path)
    assert rcfg.risk.max_drawdown_pct == 0.15
    assert rcfg.risk.max_positions == 3
    assert rcfg.risk.max_consecutive_losses == 6
    rcfg = _runner(tmp_path, risk={
        "max_drawdown_pct": 0.99, "max_positions": 99})
    assert rcfg.risk.max_drawdown_pct == 0.15
    assert rcfg.risk.max_positions == 3
    # Friction gate exact: spread/stop > 0.10 refuses,
    # at 0.10 stands, a hair over refuses.
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.20).refused is False
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.2000000001).refused is True
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.30).refused is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL],
                     "note": "demo only, not paused"})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
