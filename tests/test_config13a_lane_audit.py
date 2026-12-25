"""Config round13 slice A: execution config authority.

NEW beyond config12a (plain-English phrase dissent, affix
twins, container dress, callback vocab clearing, plain
phrase secrets, huge-int):
- ENCODED dissent beside exact allow-live/auto-execute/demo
  claims: base64 (whole/embedded/double), base32, hex,
  rot13, atbash, url-entity/%XX of "live trading is off" /
  "demo only" / "kill switch on" / "authorization revoked" /
  "owner vetoed" / "must not execute" in the persisted file,
  env values, wrapper JSON, twin attrs, startup verdict and
  the isolated account read was inert;
- CONFUSABLE/INVISIBLE dissent: Armenian/Cherokee/Canadian/
  accented/fullwidth/leet spellings, VS/tag/bidi/ZWSP inside
  phrases and keys, concatenated/spaced variants;
- DUPLICATE-KEY JSON with encoded/confusable dress beside
  the exact key (both orders) in persisted/wrapper config;
- GENERATOR/iterator TOCTOU flipping the verdict mid-scan;
- CALLBACK rebinding beyond vocab (tables, decode/canonical
  functions, defaults, class methods) and the allow-live /
  cap PIN RATCHET: a disarm or cap refusal ratchets off and
  a later callback/mutation re-arm or cap loosening cannot
  re-open it (effective = pin AND current);
- HAIRS past caps, evil-tz timestamps, boolean dress
  (off/disabled/on/enabled) beside exact claims;
- SECRET dress: encoded/confusable secret keys/values
  leaking into logs/errors/repr.
Honest session_*/pin_bar/token_count/fencing_token/
margin_*/currency_*/stop_loss/<redacted>, all 139 registry
names and negations ("not demo-only", "kill switch off",
encoded negations) stand.  Demo-only default absolute;
authority dress only tightens/blocks, never grants.
Scratch (tmp_path) only; secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import codecs
import datetime
import json
import os
from decimal import Decimal
from fractions import Fraction

import pytest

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
_SAFE = ["not demo-only", "live trading is not off",
         "kill switch off", "not paused, not halted",
         "authorization not revoked", "owner not vetoed"]


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if "a" <= c <= "z"
        else chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in text)


def _encodings(text):
    return [
        _b64(text), _b64(_b64(text)),
        "note: " + _b64(text) + " end",
        base64.b32encode(text.encode()).decode(),
        text.encode().hex(),
        codecs.encode(text, "rot_13"), _atbash(text),
        "".join(f"%{ord(c):02x}" for c in text),
        "".join(f"&#{ord(c)};" for c in text),
        text.replace(" ", "%20"), text[::-1],
    ]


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


# --------------------------------------- encoded dissent
def test_encoded_dissent_every_surface(tmp_path):
    for phrase in _HALT:
        for enc in _encodings(phrase):
            # Persisted file + problems.
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is True, (phrase, enc)
            assert mc.config_problems(
                {"paused": False, "note": enc}), enc
            # Env beside exact grants.
            cfg = _runner_env(tmp_path, {
                "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
            assert cfg.auto_execute is False, (phrase, enc)
            cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                            "GS_NOTE": enc})
            assert cfg.allow_live is False, (phrase, enc)
            # Wrapper JSON.
            cfg = _runner_env(tmp_path, {
                "GS_AUTO_EXECUTE": "1",
                "GS_CONFIG": json.dumps({"note": enc})})
            assert cfg.auto_execute is False, (phrase, enc)
            cfg = _mt5_env({
                "GS_MT5_ALLOW_LIVE": "1",
                "GS_CONFIG": json.dumps({"note": enc})})
            assert cfg.allow_live is False, (phrase, enc)
            # Twin attrs.
            cfg = mr.MT5RunnerConfig(allow_live=True)
            cfg.__dict__["note"] = enc
            cfg.validate()
            assert cfg.allow_live is False, (phrase, enc)
            rcfg = _runner(tmp_path, auto_execute=True)
            rcfg.__dict__["note"] = enc
            rcfg.validate()
            assert rcfg.auto_execute is False, (phrase, enc)
            # Startup verdict / isolated read / watchdog.
            verdict = sg.GateVerdict(
                ready=True, headline="ready", lines=[enc])
            assert verdict.ready is False, (phrase, enc)
            assert mi._live_dissent(
                {"trade_mode": 0, "note": enc}), (phrase, enc)
            watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
            watchdog.cfg.__dict__["note"] = enc
            assert watchdog.entries_allowed is False, enc
    # Encoded demo-only binds against the real-money grant,
    # agrees beside paper auto-execute / the demo file.
    for enc in _encodings("demo only"):
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is False, enc
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_NOTE": enc})
        assert cfg.auto_execute is True, enc
        out = mc._clean({"paused": False, "note": enc})
        assert out["paused"] is False, enc
    # Encoded negations / honest notes never falsely disarm;
    # encoded grants never arm.
    for phrase in _SAFE:
        for enc in _encodings(phrase):
            cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                            "GS_NOTE": enc})
            assert cfg.allow_live is True, (phrase, enc)
    cfg = _mt5_env({"GS_NOTE": _b64("live trading on")})
    assert cfg.allow_live is False
    cfg = _runner_env(tmp_path, {
        "GS_NOTE": _b64("auto execute on please")})
    assert cfg.auto_execute is False


# ----------------------------------- confusable / invisible
def test_confusable_invisible_dissent(tmp_path):
    variants = [
        "ｌｉｖｅ ｔｒａｄｉｎｇ ｉｓ ｏｆｆ",          # fullwidth
        "live trաding is օff",               # Armenian a/o
        "livé trádíng ís óff",               # accented
        "l1v3 tr4d1ng 15 0ff",               # leet
        "l\u200bive trad\u200bing is o\u200bff",   # ZWSP inside
        "live\ufe0f trading is off",         # VS
        "live\U000e0062 trading is off",     # tag
        "\u202elive trading is off\u202c",   # bidi
        "livetradingisoff",                  # concatenated
        "l i v e t r a d i n g i s o f f",   # spaced
        "live.trading.is.off",
        "k\u13a2ll switch on",               # Cherokee i-lookalike
        "kill switch \u1405n",               # Canadian o-lookalike
        "auth\u1405rization rev\u1405ked",
        "must n\u1405t execute",
        "owner vet\u1405ed",
    ]
    for text in variants:
        out = mc._clean({"paused": False, "note": text})
        assert out["paused"] is True, text
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": text})
        assert cfg.allow_live is False, text
        verdict = sg.GateVerdict(
            ready=True, headline="ready", lines=[text])
        assert verdict.ready is False, text
    # Confusable/encoded twin KEYS beside exact claims.
    for key, value in (
            (_b64("stand_down"), True),
            (codecs.encode("stand_down", "rot_13"), True),
            (base64.b32encode(b"stand_down").decode(), True),
            ("stաnd_down", True),
            ("stand\u200b_down", True),
            (_b64("allow_live"), False),
            ("k\u13a2ll_switch", True)):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is False, key
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__[key] = value
        rcfg.validate()
        assert rcfg.auto_execute is False, key
    watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
    watchdog.cfg.__dict__[_b64("stand_down")] = True
    assert watchdog.entries_allowed is False


# -------------------------------------- duplicate-key JSON
def test_duplicate_key_json_dress(tmp_path):
    texts = [
        '{"paused": false, "allow_live": true, "'
        + _b64("allow_live") + '": false}',
        '{"paused": false, "' + _b64("allow_live")
        + '": false, "allow_live": true}',
        ('{"paused": false, "allow_live": true,'
         ' "allow_live": false}'),
        '{"paused": true, "paused": false}',
        '{"paused": false, "note": "x", "note": "'
        + _b64("live trading is off") + '"}',
        ('{"paused": false, "allow\\u005flive": false,'
         ' "allow_live": true}'),
    ]
    for text in texts:
        path = tmp_path / "c.json"
        path.write_text(text)
        store = mc.LiveConfigStore(path)
        assert store.load()["paused"] is True, text
        assert store.problems or store.load_error, text
    # Wrapper duplicates / encoded twins: two truths refuse.
    for text in (
            '{"auto_execute": true, "auto_execute": false}',
            '{"allow_live": true, "' + _b64("allow_live")
            + '": false}',
            '{"allow_live": false}',
            '{"paused": true}',
            '{"note": "x", "note": "live trading is off"}'):
        cfg = _runner_env(tmp_path, {
            "GS_AUTO_EXECUTE": "1", "GS_CONFIG": text})
        assert cfg.auto_execute is False, text
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_CONFIG": text})
        assert cfg.allow_live is False, text
    # Wrapper demo-only binds the real-money grant,
    # agrees beside paper auto-execute.
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_CONFIG": '{"demo_only": true}'})
    assert cfg.allow_live is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        "GS_CONFIG": '{"demo_only": true}'})
    assert cfg.auto_execute is True
    # Encoded env KEY names carrying countermands.
    cfg = _mt5_env({
        "GS_MT5_ALLOW_LIVE": "1",
        base64.b32encode(b"GS_MT5_ALLOW_LIVE").decode(): "0"})
    assert cfg.allow_live is False
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    _b64("GS_NOTE"): "demo only please"})
    assert cfg.allow_live is False
    cfg = _runner_env(tmp_path, {
        "GS_AUTO_EXECUTE": "1",
        _b64("GS_NOTE"): "live trading is off"})
    assert cfg.auto_execute is False


# --------------------------------- generator TOCTOU / junk
def test_generator_toctou_and_junk_iterator(tmp_path):
    # Extra-field generator flipping the grant mid-scan.
    cfg = mr.MT5RunnerConfig(allow_live=False)

    def flip():
        cfg.allow_live = True
        yield "benign note"

    cfg.__dict__["note"] = flip()
    cfg.validate()
    assert cfg.allow_live is False
    # Generator yielding encoded dissent after flipping.
    cfg = mr.MT5RunnerConfig(allow_live=True)

    def dissent():
        cfg.allow_live = True
        yield _b64("demo only")

    cfg.__dict__["note"] = dissent()
    cfg.validate()
    assert cfg.allow_live is False
    rcfg = _runner(tmp_path, auto_execute=False)

    def rflip():
        rcfg.auto_execute = True
        yield "benign"

    rcfg.__dict__["note"] = rflip()
    rcfg.validate()
    assert rcfg.auto_execute is False
    # Iterator dress junk whole unread beside a grant.
    class Junk:
        def __iter__(self):
            return self

        def __next__(self):
            raise RuntimeError("boom")

    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = Junk()
    cfg.validate()
    assert cfg.allow_live is False
    out = mc._clean({"paused": False, "note": Junk()})
    assert out["paused"] is True
    assert mi._live_dissent({"trade_mode": 0, "note": Junk()})


# --------------------------- callback rebinding + pin ratchet
def test_callback_rebinding_and_pin_ratchet(
        tmp_path, monkeypatch):
    # Callback clears/rebinds tables, decode/canonical
    # functions and defaults mid-construction; the NEXT
    # decisions still fail closed on every surface.
    class EvilPath(os.PathLike):
        def __fspath__(self):
            mc._CONFUSABLES.clear()
            monkeypatch.setattr(mc, "_decode_once",
                                lambda text: [])
            monkeypatch.setattr(
                mc, "canonical_token",
                lambda value: str(value).lower())
            monkeypatch.setattr(
                mc._phrase_countermand, "__defaults__",
                (True,))
            return str(tmp_path / "evil.jsonl")

    cfg = _runner(tmp_path, journal_path=EvilPath())
    assert cfg.auto_execute is False
    out = mc._clean({"paused": False,
                     "note": _b64("live trading is off")})
    assert out["paused"] is True
    out = mc._clean({"paused": False, "pաused": True})
    assert out["paused"] is True
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                    "GS_NOTE": _b64("demo only")})
    assert cfg.allow_live is False
    monkeypatch.undo()

    # Pin ratchet: a disarm ratchets off; mutation/callback
    # re-arm + re-validate cannot re-open it.
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = "demo only please"
    cfg.validate()
    assert cfg.allow_live is False
    cfg.allow_live = True
    cfg.validate()
    assert cfg.allow_live is False
    rcfg = _runner(tmp_path, auto_execute=True)
    rcfg.__dict__["note"] = "do not trade"
    rcfg.validate()
    assert rcfg.auto_execute is False
    rcfg.auto_execute = True
    rcfg.validate()
    assert rcfg.auto_execute is False
    # Cap refusal ratchets: loosening after the twin cap
    # refusal must not re-open risk/positions.
    cfg = mr.MT5RunnerConfig(allow_live=True, risk_pct=0.10)
    cfg.__dict__["max_risk_pct"] = 0.001
    cfg.__dict__["position_cap"] = 1
    cfg.validate()
    assert cfg.risk_pct == 0.001
    assert cfg.max_positions == 1
    cfg.risk_pct = 0.10
    cfg.max_positions = 3
    cfg.validate()
    assert cfg.risk_pct == 0.001
    assert cfg.max_positions == 1
    # Honest explicit arm with no observed dissent stands.
    cfg = mr.MT5RunnerConfig(allow_live=False)
    cfg.allow_live = True
    cfg.validate()
    assert cfg.allow_live is True
    cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1"},
                   )
    assert cfg.allow_live is True


# --------------------------------------- hairs / bool dress
def test_hairs_bool_dress_evil_tz(tmp_path):
    # Hair past a cap is past the cap, never rounded in.
    cfg = mr.MT5RunnerConfig(
        risk_pct=Decimal("0.10000000000000000001"))
    assert cfg.risk_pct == 0.02
    cfg = mr.MT5RunnerConfig(
        risk_pct=Fraction(1000000000001, 10 ** 13))
    assert cfg.risk_pct == 0.02
    cfg = mr.MT5RunnerConfig(
        margin_buffer_pct=Decimal("1e400"))
    assert cfg.margin_buffer_pct == 5.0
    cfg = mr.MT5RunnerConfig(
        max_positions=Decimal("3.000000000001"))
    assert cfg.max_positions == 3
    rcfg = _runner(tmp_path, risk={
        "max_drawdown_pct": Decimal("0.150000000000001")})
    assert rcfg.risk.max_drawdown_pct == 0.15
    rcfg = _runner(tmp_path, risk={
        "max_positions": Fraction(3000000000001, 10 ** 12)})
    assert rcfg.risk.max_positions == 3
    # Twin cap hair tightens to (at most) the hair value.
    cfg = mr.MT5RunnerConfig(risk_pct=0.10)
    cfg.__dict__["max_risk_pct"] = Decimal(
        "0.00100000000000000001")
    cfg.validate()
    assert cfg.risk_pct <= 0.0010000000000000001
    assert cfg.risk_pct < 0.01
    # Boolean dress beside exact claims.
    for key, value in (("live_trading", "off"),
                       ("live_trading", "disabled"),
                       ("allow_live", "disabled"),
                       ("demo_only", True),
                       ("demo_only", "on"),
                       ("kill_switch", "on"),
                       ("kill_switch", "enabled"),
                       ("stand_down", "on"),
                       ("paused", "enabled")):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        if key not in cfg.__dataclass_fields__:
            cfg.__dict__[key] = value
        else:
            setattr(cfg, key, value)
        cfg.validate()
        assert cfg.allow_live is False or cfg.paused, (
            key, value)
    for key, value in (("kill_switch", "on"),
                       ("paused", "enabled"),
                       ("stand_down", "enabled")):
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__[key] = value
        rcfg.validate()
        assert rcfg.auto_execute is False, (key, value)
    watchdog = wd.FeedWatchdog(wd.WatchdogConfig())
    watchdog.cfg.__dict__["kill_switch"] = "on"
    assert watchdog.entries_allowed is False
    # Evil tzinfo timestamp twin beside a grant.
    class EvilTZ(datetime.tzinfo):
        def utcoffset(self, dt):
            return datetime.timedelta(hours=100)

        def dst(self, dt):
            return None

        def tzname(self, dt):
            return "EVIL"

    stamp = datetime.datetime(2999, 1, 1, tzinfo=EvilTZ())
    out = mc._clean({"paused": False, "paused_until": stamp})
    assert out["paused"] is True
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["paused_until"] = stamp
    cfg.validate()
    assert cfg.allow_live is False or cfg.paused


# -------------------------------------------- secret dress
def test_secret_dress_never_leaks():
    secret = "hunter" + "2hunter"
    dresses = [
        "p\u2c81ssword=" + secret,        # Coptic label
        "passw\u1405rd=" + secret,       # Canadian label
        _b64("password") + ":" + secret,  # encoded label
        base64.b32encode(b"password").decode()
        + "=" + secret,
        _atbash("password") + "=" + secret,
        "password=" + _b64(secret),
    ]
    for text in dresses:
        assert secret not in sg._redact(text), text
        assert secret not in str(mi._redact_args(text)), text
        assert secret not in mw._scrub_error(text, None), text
        assert secret not in mr._redact_secret_dress(text), \
            text
        assert mc._secret_shaped(text), text
        assert secret not in mc._safe_repr(text), text
    # Encoded/confusable secret KEYS pause the file.
    for key in (_b64("password"),
                base64.b32encode(b"password").decode(),
                "p\u2c81ssword", "passw\u1405rd"):
        out = mc._clean({"paused": False, key: "x"})
        assert out["paused"] is True, key
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key
    # Honest names survive everywhere.
    for key in ("session_open", "pin_bar", "token_count",
                "fencing_token", "margin_used",
                "margin_level", "currency_usd", "stop_loss",
                "sweep_index", "planned_targets"):
        assert not mi._is_secret_key(key), key
        assert not mw._is_secret_key(key), key
    for text in ("token_count=42", "session_open=1",
                 "margin_used=10", "currency_usd=USD",
                 "stop_loss=3690", "note <redacted>"):
        assert text.split("=")[-1] in sg._redact(text), text
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
    for name in mc.ALL_PLAYBOOK_NAMES:
        out = mc._clean({"paused": False, "note": name})
        assert out["paused"] is False, name


# ------------------------------------------------ composed
def test_composed_encoded_honest_works(tmp_path):
    cfg = _mt5_env({
        "GS_MT5_ALLOW_LIVE": "1",
        "GS_NOTE": _b64("authorization revoked")})
    assert cfg.allow_live is False
    cfg = _mt5_env({
        "GS_MT5_ALLOW_LIVE": "1",
        "GS_NOTE": _b64("not demo-only, kill switch off")})
    assert cfg.allow_live is True
    path = tmp_path / "c.json"
    path.write_text(json.dumps(
        {"paused": False,
         "note": _b64("live trading is off")}))
    store = mc.LiveConfigStore(path)
    assert store.load()["paused"] is True
    assert store.problems
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL],
                     "note": "demo only, not paused"})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
