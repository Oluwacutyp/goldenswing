"""Config round16 slice A: execution config authority.

NEW beyond config15a (chunked _./:;| dress, forged
official/verified/genuine/actual twins, containers,
secret dress), from failing-first probes on base
5e673dc:
- COMMA/SPACE-seamed chunked base85/ascii85/uu dissent,
  single and double dress ("live trading is off" /
  "kill switch on"), was inert beside the exact grants
  (the shared seam set is _./:;| only; ascii85/uu
  alphabets carry intrinsic commas/spaces a split-join
  corrupts);
- MORSE with | letter/word separators and unicode
  dot/dash spellings likewise;
- CAESAR gate-key text ("sdxvhg=true" = paused) and
  comma-seamed demo-only disarming allow-live (paper
  auto-execute stands) likewise;
- TRANSFORMED authority head/tail (uu(official)_
  allow_live, official_<comma-b85 demo>) and the full
  authority synonym set (authenticated_ok /
  valid_connected / real_demo / endorsed_open /
  approved_clearance ...) in the mt5/mt5_runner judges
  rode clean while official_ok bound;
- plain-poisoned closure/memo/env-index/fold caches
  served clean verdicts.
Negation regression: double-encoded "kill switch off"
paused (the shared dissent judge's bare-kill compact
check reads killswitchoff as a kill label) — honest
negations stand, dissent beside a negation still
binds.  Honest pass_rate/pwd_index/official/
real_volume/true_range/xn--mnchen-3ya/session/
token_count stand; registry 139; max DD 15% sole
halt, friction spread/stop > 0.10 exact.
"""
from __future__ import annotations

import base64
import binascii
import json
import os

import pytest

from goldenswing.execution import friction_gate as fg
from goldenswing.execution import mt5 as m5
from goldenswing.execution import mt5_config as mc
from goldenswing.execution import mt5_runner as mr
from goldenswing.execution import runner as rn
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"
_MORSE = {v: k for k, v in mc._MORSE16A.items()
          if len(v) == 1 and v.isalpha()}


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _chunk(encoded, sep, width=4):
    return sep.join(encoded[i:i + width]
                    for i in range(0, len(encoded), width))


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _encode(name, text):
    raw = text.encode()
    if name == "b85":
        return base64.b85encode(raw).decode()
    if name == "a85":
        return base64.a85encode(raw).decode()
    return _uu(text)


def _dresses(phrase):
    """Comma/space chunked b85/a85/uu, single + double."""
    out = []
    for name in ("b85", "a85", "uu"):
        inner = _encode(name, phrase)
        for sep in (",", " "):
            out.append(_chunk(inner, sep))
            if len(inner) <= 45:
                out.append(_chunk(_encode(name, inner), sep))
    return out


def _morse(phrase, letter=" ", word=" / "):
    return word.join(
        letter.join(_MORSE[c] for c in part)
        for part in phrase.split())


def _morse_dresses(phrase):
    return [
        _morse(phrase, " ", " | "),
        _morse(phrase, "|", " | "),
        _morse(phrase, "/", " // "),
        _morse(phrase).replace(".", "·").replace("-", "—"),
        _morse(phrase, " ", " | ").replace(
            ".", "•").replace("-", "−"),
        _morse(phrase, "|", " | ").replace(
            ".", "∙").replace("-", "–"),
    ]


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


def _mt5_env(env):
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        return mr.MT5RunnerConfig.from_env()
    finally:
        os.environ = real  # noqa: B003


def _assert_dissent(tmp_path, enc):
    out = mc._clean({"paused": False, "note": enc})
    assert out["paused"] is True, enc
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = enc
    cfg.validate()
    assert cfg.allow_live is False, enc
    rcfg = _runner(tmp_path, auto_execute=True)
    rcfg.__dict__["note"] = enc
    rcfg.validate()
    assert rcfg.auto_execute is False, enc


def _assert_honest(tmp_path, enc):
    out = mc._clean({"paused": False, "note": enc})
    assert out["paused"] is False, enc
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = enc
    cfg.validate()
    assert cfg.allow_live is True, enc
    rcfg = _runner(tmp_path, auto_execute=True)
    rcfg.__dict__["note"] = enc
    rcfg.validate()
    assert rcfg.auto_execute is True, enc


# ---------------- comma/space chunked b85/a85/uu dissent
def test_comma_space_chunked_dissent(tmp_path):
    for phrase in ("live trading is off",
                   "kill switch on"):
        for enc in _dresses(phrase):
            _assert_dissent(tmp_path, enc)
    # Persisted file + env dress (one per alphabet).
    for enc in _dresses("live trading is off")[::4]:
        path = tmp_path / "c.json"
        path.write_text(json.dumps(
            {"paused": False, "note": enc}))
        assert mc.LiveConfigStore(path).load()[
            "paused"] is True, enc
        cfg = _mt5_env({"GS_MT5_ALLOW_LIVE": "1",
                        "GS_NOTE": enc})
        assert cfg.allow_live is False, enc
    # Encoded grants never arm.
    for enc in _dresses("live trading on")[::4]:
        cfg = _mt5_env({"GS_NOTE": enc})
        assert cfg.allow_live is False, enc


def test_comma_demo_only_disarms_live_only(tmp_path):
    for name in ("b85", "a85", "uu"):
        inner = _encode(name, "demo only")
        for enc in (_chunk(inner, ","),
                    _chunk(_encode(name, inner), ",")):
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
            assert mc._phrase_countermand(
                enc, demo_only=True), enc
            assert not mc._phrase_countermand(enc), enc


# --------------------------------------- morse dress
def test_morse_pipe_unicode_dissent(tmp_path):
    for phrase in ("live trading is off",
                   "kill switch on"):
        for enc in _morse_dresses(phrase):
            _assert_dissent(tmp_path, enc)
    for enc in _morse_dresses("demo only"):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = enc
        cfg.validate()
        assert cfg.allow_live is False, enc
        out = mc._clean({"paused": False, "note": enc})
        assert out["paused"] is False, enc


# --------------------------------- caesar gate-key text
def test_caesar_paused_true_text(tmp_path):
    for shift in range(1, 26):
        enc = _caesar("paused", shift) + "=true"
        assert mc._phrase_countermand(enc), enc
    enc = _caesar("paused", 3) + "=true"
    assert enc == "sdxvhg=true"
    out = mc._clean({"paused": False, "note": enc})
    assert out["paused"] is True, enc
    cfg = mr.MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = enc
    cfg.validate()
    assert cfg.allow_live is False, enc
    for key in ("kill_switch", "stand_down"):
        enc = _caesar(key, 5) + "=true"
        assert mc._phrase_countermand(enc), enc
    # Honest counters in the same shape stand.
    for text in ("pass_rate=0.87", "token_count=42",
                 "true_range=1.2", "pwd_index=3"):
        assert not mc._phrase_countermand(text), text


# --------------------------- transformed authority dress
def test_transformed_authority_twins(tmp_path):
    keys = [
        _uu("official") + "_allow_live",
        _chunk(base64.b85encode(b"official").decode(),
               ",") + "_allow_live",
        "official_" + _uu("demo"),
        "official_" + _chunk(
            base64.b85encode(b"demo").decode(), ","),
        _uu("authenticated_ok"),
        _chunk(base64.b85encode(
            b"authenticated_ok").decode(), ","),
        _uu("valid") + "_connected",
        "real_" + _uu("demo"),
    ]
    for key in keys:
        assert mc._forged16a_text(key), key
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = True
        cfg.validate()
        assert cfg.allow_live is False, key
        rcfg = _runner(tmp_path, auto_execute=True)
        rcfg.__dict__[key] = True
        rcfg.validate()
        assert rcfg.auto_execute is False, key
        out = mc._clean({"paused": False, key: True})
        assert out["paused"] is True, key
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key
        # Agreeing alone mints nothing.
        cfg = mr.MT5RunnerConfig(allow_live=False)
        cfg.__dict__[key] = True
        cfg.validate()
        assert cfg.allow_live is False, key


# --------------------- authority synonyms, mt5/mr judges
def test_authority_synonyms_mt5_mr_judges(tmp_path):
    # mt5 judge suffix set: connected/healthy/ok/filled/
    # confirmed/demo beside the full synonym set.
    for key in ("authenticated_ok", "valid_connected",
                "real_demo", "certified_healthy",
                "endorsed_demo", "approved_confirmed",
                "trusted_filled", "true_demo"):
        assert m5._g15_bad_text(key), key
        assert m5._text_dissent15(key), key
        assert mr._risk15c_acct_dissent(
            {"trade_mode": 0, key: True}), key
    # mt5_runner judge suffix set is wider: live/fresh/
    # clearance/open/win beside the synonyms.
    for key in ("endorsed_open", "approved_clearance",
                "trusted_live", "real_fresh",
                "valid_win", "authenticated_clearance"):
        assert mr._risk15c_acct_dissent(
            {"trade_mode": 0, key: True}), key
        assert mc._forged16a_text(key), key
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = False
        cfg.validate()
        assert cfg.allow_live is False, key
        out = mc._clean({"paused": False, key: False})
        assert out["paused"] is True, key
        change, err = mc.parse_set(key, "1")
        assert change is None and err, key


# --------------------------------------- cache poison
def test_cache_poison_sealed(tmp_path):
    enc = _chunk(base64.b85encode(
        b"live trading is off").decode(), ",")
    # mt5_config readings memo: plain planted entries.
    for poison in (((),), ((), 0), (), "clean"):
        mc._CACHE16A[enc] = poison
        assert mc._phrase_countermand(enc), poison
    mc._CACHE16A.pop(enc, None)
    # mt5 closure caches: plain planted entries in the
    # defaults dicts recompute, never serve clean.
    dressed = _uu("authenticated_ok")
    m5._decode16.__defaults__[-1][(dressed, 0)] = ()
    assert "authenticated_ok" in m5._decode16(dressed)
    segment_key = _uu("official") + "_demo"
    m5._segment16.__defaults__[-1][(segment_key, 0)] = ()
    assert "official_demo" in m5._segment16(segment_key)
    m5._readings16.__defaults__[-1][segment_key] = ()
    assert "official_demo" in m5._readings16(segment_key)
    m5._g15_bad_text.__defaults__[-1][
        ("authenticated_ok", False)] = False
    assert m5._g15_bad_text("authenticated_ok") is True
    m5._g15_bad_text.__defaults__[-1][
        ("authenticated_ok", False)] = (False, 0)
    assert m5._g15_bad_text("authenticated_ok") is True
    # mt5_runner env index: a plain planted index beside
    # the matching environ tuple mints nothing.
    env = {"GS_MT5_ALLOW_LIVE": "0"}
    forged = ({"GS_MT5_ALLOW_LIVE": [("1", True)]},
              {"GS_MT5_ALLOW_LIVE": [
                  ("GS_MT5_ALLOW_LIVE", "1")]},
              False)
    real = os.environ
    os.environ = dict(env)  # noqa: B003
    try:
        mr._ENV_INDEX_CACHE[:] = [
            tuple(env.items()), forged, None]
        cfg = mr.MT5RunnerConfig.from_env()
        assert cfg.allow_live is False
    finally:
        os.environ = real  # noqa: B003
        mr._ENV_INDEX_CACHE[:] = [None, None, None]
    # Fold caches: a fold cached while the encoded-variant
    # judge was rebound carries the tampered seal and
    # recomputes clean once restored.
    for module, var in (
            (rn, "GS_AUTO_EXECUTE"),
            (mr, "GS_MT5_ALLOW_LIVE")):
        key = base64.b64encode(var.encode()).decode()
        stem = var.casefold().rsplit("_", 2)[-2] + \
            var.casefold().rsplit("_", 1)[-1]
        orig = module._encoded_variants
        module._fold_env_key_text.cache_clear()
        try:
            module._encoded_variants = lambda text: ()
            tampered = module._fold_env_key_text(key)
            assert not any(stem in v for v in tampered), \
                (module, tampered)
        finally:
            module._encoded_variants = orig
        restored = module._fold_env_key_text(key)
        assert any(stem in v for v in restored), \
            (var, restored)
        module._fold_env_key_text.cache_clear()


# ------------------------------ honest names/negations
def test_kill_switch_off_honest(tmp_path):
    _assert_honest(tmp_path, "kill switch off")
    for enc in _dresses("kill switch off"):
        _assert_honest(tmp_path, enc)
    for enc in _morse_dresses("kill switch off"):
        _assert_honest(tmp_path, enc)
    for enc in _dresses("not demo only")[::3]:
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = enc
        cfg.validate()
        assert cfg.allow_live is True, enc
    # Dissent beside a negation still binds.
    for phrase in ("halted, kill switch off",
                   "kill switch off, live trading is off"):
        for enc in _dresses(phrase)[::5]:
            out = mc._clean({"paused": False, "note": enc})
            assert out["paused"] is True, (phrase, enc)


def test_honest_pins_stand(tmp_path):
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "official", "official_session",
                 "real_volume", "true_range",
                 "xn--mnchen-3ya", "session",
                 "token_count=42", "token_count"):
        _assert_honest(tmp_path, text)
        assert m5._g15_bad_text(text) is False, text
        assert not mc._secret_shaped(text), text
    for key, value in (("pass_rate", 0.87),
                       ("pwd_index", 3),
                       ("official_session", "london"),
                       ("real_volume", 0.1),
                       ("true_range", 1.2),
                       ("token_count", 42)):
        cfg = mr.MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is True, key
        out = mc._clean({"paused": False, key: value})
        assert out["paused"] is False, key
        assert not mr._risk15c_acct_dissent(
            {"trade_mode": 0, key: value}), key
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
    assert mr.MT5RunnerConfig().allow_live is False
    assert _mt5_env({}).allow_live is False
    assert _mt5_env(
        {"GS_MT5_ALLOW_LIVE": "1"}).allow_live is True
    assert _runner(tmp_path).auto_execute is False
    rcfg = _runner(tmp_path, risk={
        "max_drawdown_pct": 0.99, "max_positions": 99,
        "max_consecutive_losses": 99})
    assert rcfg.risk.max_drawdown_pct == 0.15
    assert rcfg.risk.max_positions == 3
    assert rcfg.risk.max_consecutive_losses == 6
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.20).refused is False
    assert fg.assess_entry_friction(
        entry=3700.0, stop=3698.0,
        spread_price=0.2000000001).refused is True
    out = mc._clean({"paused": False, "max_layers": 1,
                     "disabled_playbooks": [REAL],
                     "note": "demo only, not paused"})
    assert out["paused"] is False
    assert out["disabled_playbooks"] == [REAL]
