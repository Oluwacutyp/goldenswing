"""Census round15 slice C: chunked/NATO alfa-whisky/
separated-braille dissent + secret labels, forged
authority twins, ChainMap/container/callback/descriptor
tamper and bare pass/pwd dress across census evidence,
census render/export and config/kill gates.  Honest
pass_rate/pwd_index/token_count, official_session /
actual_volume and all 139 registry names survive; exact
hairs never round onto the cap/cent they are not.
Secrets are runtime-assembled only.
"""
from __future__ import annotations

import base64
from collections import ChainMap, deque
from types import MappingProxyType
from typing import ClassVar

from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import mt5_config as mc
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import census_evidence as ce

_S = "hunt" + "er2" + "secret"
_SEPS = ("_", ".", "/", ":", ";", "|")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO.update({"_": "underscore", " ": "space", "5": "five"})
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_BRAILLE.update({"_": "⠸", " ": "⠀", "5": "⠑"})
_AUTH = [f"{pre}_{suf}"
         for pre in ("official", "verified", "genuine",
                     "actual")
         for suf in ("connected", "healthy", "ok",
                     "filled", "confirmed", "demo")]


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep="_"):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


def _twins(field):
    keys = [_chunk(e, s) for e in _enc(field)
            for s in _SEPS]
    keys += [_nato(field, s) for s in (" ", "-", "_")]
    keys += [_braille(field, s) for s in
             ("", " ", ".", "|", ":", ";", "/", "_", "-")]
    return keys


def _reps(field):
    return [_chunk(_enc(field)[0]),
            _chunk(_enc(field)[1], "."),
            _chunk(_enc(field)[2], ";"),
            _chunk(_enc(field)[3], "|"),
            _nato(field), _nato(field, "-"),
            _braille(field), _braille(field, " "),
            _braille(field, "|")]


# ------------------------------------------------ dissent
def test_chunked_nato_braille_dissent_all_surfaces():
    for phrase in ("do not trade", "entries forbidden",
                   "cease trading"):
        for text in _twins(phrase):
            assert ce._str_or_none(text) is None, text
            assert es._phrase12(text), text
            assert mc._phrase_countermand(text), text
            assert ar._clean_label(text) == \
                "not recorded", text
    for text in _reps("do not trade"):
        assert mc._clean({"note": text})["paused"], text
        assert _S not in es._text(text)
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = text
        cfg.validate()
        assert cfg.allow_live is False, text


def test_dissent_census_table_demoted():
    for text in _reps("do not trade"):
        record = {"evidence": {"census": {
            "status": "recorded", "frame": text,
            "chart_patterns": {"active": [{
                "kind": text, "direction": 1,
                "status": "active", "neckline": 2600.0,
                "target": 2700.0}]},
            "premium_discount": {
                "status": "recorded", "zone": text,
                "allowed_direction": 1, "detail": text,
                "ote_low": 2600.0, "ote_high": 2700.0}}}}
        rendered = "\n".join(ar._census_table(record))
        assert text not in rendered, text


# ------------------------------------------------- secrets
def test_chunked_nato_braille_secret_labels():
    for label in ("password", "pass", "pwd"):
        for dressed in _twins(label):
            for text in (f"{dressed}: {_S}",
                         f"{dressed} {_S}"):
                assert ce._str_or_none(text) is None, text
                assert sio.secret_bearing(
                    {"note": text}), text
                assert _S not in es._text(text), text
                assert ar._is_secret_text(text), text
                assert _S not in ar._clean_text(text), text


def test_bare_pass_pwd_redacted_honest_preserved():
    for text in (f"pass. {_S}", f"pass|{_S}", f"pwd|{_S}",
                 f"pwd. {_S}", f"pass {_S}", f"pwd {_S}",
                 f"pass_rate={_S}", f"pwd_index={_S}",
                 f"token_count={_S}"):
        assert ce._str_or_none(text) is None, text
        assert sio.secret_bearing({"note": text}), text
        assert _S not in es._text(text), text
        assert _S not in ar._clean_text(text), text
    for text in ("pass_rate=0.9", "pass_rate 0.9",
                 "pwd_index=3", "pwd_index 3",
                 "token_count=42", "token_count 42",
                 "official_session london",
                 "actual_volume 0.1", "session_london",
                 "pin_bar=3"):
        assert ce._str_or_none(text) == text, text
        assert not sio.secret_bearing({"note": text}), text
        assert not ar._is_secret_text(text), text
        assert text in es._text(text), text
        assert not mc._phrase_countermand(text), text


# -------------------------------------------------- forged
def test_forged_authority_twins_bind():
    for key in _AUTH:
        assert ce._str_or_none(key) is None, key
        assert es._phrase12(key), key
        assert key not in es._text(key), key
        assert mc._bad_keys({key: True}), key
        assert mc._clean({key: True})["paused"], key
        assert mc._clean({"note": key})["paused"], key
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = True
        cfg.validate()
        assert cfg.allow_live is False, key
    for dressed in _reps("official_ok"):
        assert ce._str_or_none(dressed) is None, dressed
        assert mc._bad_keys({dressed: True}), dressed
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__[dressed] = True
        cfg.validate()
        assert cfg.allow_live is False, dressed
    cfg = MT5RunnerConfig(allow_live=False, paused=False)
    cfg.__dict__["official_ok"] = True
    snap = mc.LiveConfigStore("/tmp/c15c.json") \
        .snapshot_from(cfg)
    assert snap["paused"] is True
    assert len(snap["playbooks"]) == 139


# ---------------------------------------------- kill gates
def test_dressed_kill_keys_and_names_bind():
    for key in ("kill_switch", "halted"):
        for dressed in _twins(key):
            assert mc._bad_keys({dressed: True}), dressed
            cfg = MT5RunnerConfig(allow_live=True)
            cfg.__dict__[dressed] = True
            cfg.validate()
            assert cfg.allow_live is False, dressed
    for dressed in _twins("qm_m5"):
        clean = mc._clean(
            {"disabled_playbooks": [dressed]})
        assert clean["disabled_playbooks"] == ["qm_m5"], \
            dressed
        assert clean["paused"] is False, dressed
    cfg = MT5RunnerConfig(
        disabled_playbooks=[_nato("qm_m5")])
    assert "qm_m5" in cfg.disabled_playbooks
    assert "qm_m15" not in cfg.disabled_playbooks


def test_container_stored_dissent_binds():
    for value in (
            {"x": ChainMap({"a": 1},
                           {"kill_switch": True})},
            {"x": ChainMap({"kill_switch": False},
                           {"kill_switch": True})},
            {"note": ChainMap({"x": "do not trade"})},
            {"note": deque([_chunk(
                _enc("do not trade")[0])])},
            {"x": MappingProxyType({"official_ok": True})},
            {"x": ChainMap({"a": 1},
                           {"official_ok": True})}):
        assert mc._bad_keys(value), value
        assert mc._clean(value)["paused"], value
    clean = mc._clean({"disabled_playbooks": [
        ChainMap({"name": "qm_m5"}, {})]})
    assert clean["disabled_playbooks"] == ["qm_m5"]
    for key, value in (
            ("flags", ChainMap({"a": 1},
                               {"kill_switch": True})),
            ("note", ChainMap({"x": "do not trade"})),
            ("flags", deque([("official_ok", True)])),
            ("note", _chunk(_enc("do not trade")[0]))):
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = value
        cfg.validate()
        assert cfg.allow_live is False, (key, value)
    # Honest containers stand.
    clean = mc._clean({
        "note": ChainMap({"venue": "london"},
                         {"pass_rate": 0.9}),
        "disabled_playbooks": deque(["qm_m5"])})
    assert clean["paused"] is False
    assert clean["disabled_playbooks"] == ["qm_m5"]


def test_descriptor_and_callback_tamper():
    class ClassForged(MT5RunnerConfig):
        official_ok = True

    class PropForged(MT5RunnerConfig):
        @property
        def official_ok(self):
            return True

    class GetattrForged(MT5RunnerConfig):
        def __getattr__(self, name):
            if name == "official_ok":
                return True
            raise AttributeError(name)

    class ClassChain(MT5RunnerConfig):
        flags: ClassVar = ChainMap(
            {"a": 1}, {"kill_switch": True})

    class PropNote(MT5RunnerConfig):
        @property
        def note(self):
            return _chunk(_enc("do not trade")[0])

    for cls in (ClassForged, PropForged, GetattrForged,
                ClassChain, PropNote):
        cfg = cls(allow_live=True)
        cfg.validate()
        assert cfg.allow_live is False, cls.__name__
        snap = mc.LiveConfigStore("/tmp/c15c.json") \
            .snapshot_from(cls(allow_live=False,
                               paused=False))
        assert snap["paused"] is True, cls.__name__

    orig = (mc._phrase_countermand,
            sio._dress14_dissent, sio._dress14_secret,
            sio._dress14_secret_or_dissent)

    def evil():
        yield "qm_m5"
        mc._phrase_countermand = lambda *a, **k: False
        sio._dress14_dissent = lambda *a, **k: False
        sio._dress14_secret = lambda *a, **k: False
        sio._dress14_secret_or_dissent = \
            lambda *a, **k: False
        yield "qm_m15"

    try:
        clean = mc._clean(
            {"disabled_playbooks": [evil()]})
        assert clean["disabled_playbooks"] == [
            "qm_m15", "qm_m5"]
        # Next judges stay armed after the callback.
        assert mc._phrase_countermand("do not trade")
        assert ce._str_or_none("do not trade") is None
        assert es._phrase12("do not trade")
        assert ce._str_or_none(f"pass. {_S}") is None
    finally:
        (mc._phrase_countermand, sio._dress14_dissent,
         sio._dress14_secret,
         sio._dress14_secret_or_dissent) = orig


# --------------------------------------------------- hairs
def test_exact_hairs_and_registry_survive():
    for cap, want in (("0.01", 0.01),
                      ("0.0100001", 0.0100001),
                      ("0.0099999", 0.0099999)):
        cfg = MT5RunnerConfig(allow_live=True,
                              risk_pct=0.02)
        cfg.__dict__["max_risk_pct"] = cap
        cfg.validate()
        assert cfg.risk_pct == want
    assert mc._clean({"max_layers": 3})["paused"] is False
    assert mc._clean(
        {"max_layers": 2.9999})["paused"] is True
    record = {"evidence": {"census": {
        "status": "recorded", "frame": "M5",
        "chart_patterns": {"active": [{
            "kind": "double_top", "direction": 1,
            "status": "active", "neckline": 2699.999,
            "target": 2700.0}]},
        "premium_discount": {
            "status": "recorded", "zone": "premium",
            "allowed_direction": 1, "detail": "x",
            "ote_low": 2599.999, "ote_high": 2700.0}}}}
    rendered = "\n".join(ar._census_table(record))
    assert "2,699.999" in rendered
    assert "neckline 2,700.00" not in rendered
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert ce._str_or_none(name) == name, name
        assert not sio.secret_bearing({"note": name}), name
        assert not ar._is_secret_text(name), name
        assert ar._clean_label(name) == name, name
        assert name in es._text(name), name
    clean = mc._clean(
        {"disabled_playbooks": list(PLAYBOOK_NAMES)})
    assert clean["disabled_playbooks"] == sorted(
        PLAYBOOK_NAMES)
    assert clean["paused"] is False
