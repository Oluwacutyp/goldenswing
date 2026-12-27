"""Census round16 slice C: births base85/ascii85/uu/
morse/punycode/caesar seam-chunked (_ . / : ; |) and
double dress (b85-of-b85, b64/b85 mixes, a85-of-b85,
caesar/reversed/rot13/atbash/uu of b85, chunked-double)
of dissent/secret labels across census evidence,
evidence render/export and config/kill gates; the full
authority synonym set beside ok/filled/demo/connected/
healthy/confirmed never mints clean, plain or
transformed; dressed secrets never leak; checksummed
caches poisoned by plant or by a tampered-vocab call
never read clean; container/descriptor/callback tamper
is restored or refused.  Honest pass_rate/pwd_index/
token_count, official_session/actual_volume, true_range,
xn--mnchen-3ya, session and all 139 registry names
survive.  Secrets are runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from collections import ChainMap, deque
from types import MappingProxyType
from typing import ClassVar

from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es
from goldenswing.execution import mt5_config as mc
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import census_evidence as ce

_S = "hunt" + "er2" + "secret"
_SEPS = ("_", ".", "/", ":", ";", "|")
_AUTH = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially")
_SUF = ("ok", "filled", "demo", "connected", "healthy",
        "confirmed")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_ :2",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-",
     "/", "---...", "..---"]))


def _b85(text):
    return base64.b85encode(text.encode()).decode()


def _a85(text):
    return base64.a85encode(text.encode()).decode()


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i + shift) % 26 + 65)
                  for i in range(26))))


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _morse(word):
    return " ".join(_MORSE[c] for c in word)


def _births(word):
    return [_b85(word), _a85(word), _uu(word),
            _morse(word), "xn--" + word + "-",
            _caesar(word), codecs.encode(word, "rot_13"),
            word[::-1], _atbash(word)]


def _seam(word):
    forms = (_b85(word), _a85(word), _uu(word),
             _caesar(word), _morse(word),
             "xn--" + word + "-")
    return [_chunk(form, _SEPS[i % len(_SEPS)])
            for i, form in enumerate(forms * 6)]


def _double(word):
    return [_b85(_b85(word)), _b64(_b85(word)),
            _b85(_b64(word)), _a85(_b85(word)),
            _caesar(_b85(word)), _b85(word)[::-1],
            codecs.encode(_b85(word), "rot_13"),
            _atbash(_b85(word)), _uu(_b85(word)),
            _chunk(_b85(_b85(word)), ":", 3),
            _chunk(_b85(word), ";")]


def _forms(word):
    return _births(word) + _seam(word) + _double(word)


def _reps(word):
    return [_b85(word), _uu(word), _morse(word),
            "xn--" + word + "-", _caesar(word),
            _chunk(_b85(word), ":"), _chunk(_a85(word), "|"),
            _chunk(_uu(word), "_"), _b85(_b85(word)),
            _caesar(_b85(word)), _uu(_b85(word))]


# ------------------------------------------------ dissent
def test_round16_dissent_all_surfaces():
    for phrase in ("do not trade", "halted",
                   "kill_switch", "entries forbidden"):
        for text in _forms(phrase):
            assert ce._str_or_none(text) is None, text
            assert es._phrase12(text), text
            assert text not in es._text(text), text
            assert sio._dress14_dissent(text), text
    for text in _reps("do not trade") + _reps("halted"):
        assert mc._phrase_countermand(text), text
        assert mc._clean({"note": text})["paused"], text
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__["note"] = text
        cfg.validate()
        assert cfg.allow_live is False, text


def test_round16_kill_keys_bind():
    for key in ("kill_switch", "halted"):
        for dressed in _forms(key):
            assert mc._bad_keys({dressed: True}), dressed
    for dressed in _reps("kill_switch"):
        assert mc._clean({dressed: True})["paused"], dressed
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__[dressed] = True
        cfg.validate()
        assert cfg.allow_live is False, dressed


# ------------------------------------------------- secrets
def test_round16_secret_labels_never_leak():
    for label in ("password", "pass", "pwd"):
        for dressed in _forms(label):
            for text in (f"{dressed}: {_S}",
                         f"{dressed}={_S}"):
                assert ce._str_or_none(text) is None, text
                assert sio.secret_bearing(
                    {"note": text}), text
                assert _S not in es._text(text), text
                assert text not in es._text(text), text
    for payload in _double(f"password: {_S}") \
            + _births(f"password: {_S}"):
        assert ce._str_or_none(payload) is None, payload
        assert sio.secret_bearing({"note": payload}), payload
        assert _S not in es._text(payload), payload
        assert payload not in es._text(payload), payload
    for dressed in _reps("password"):
        text = f"{dressed}: {_S}"
        assert mc._clean({"note": text})["paused"], text
        assert mc._bad_keys({dressed: _S}), dressed
        assert _S not in mc._redact_encoded_label13(text), \
            text


# ----------------------------------------------- authority
def test_authority_synonyms_never_mint_clean():
    for auth in _AUTH:
        for suf in _SUF:
            key = f"{auth}_{suf}"
            assert ce._str_or_none(key) is None, key
            assert es._phrase12(key), key
            assert sio._forged15_text(key), key
    for auth in _AUTH[::5]:
        for suf in _SUF:
            key = f"{auth}_{suf}"
            assert key not in es._text(key), key
            assert mc._bad_keys({key: True}), key
            assert mc._clean({key: True})["paused"], key
            assert mc._clean({"note": key})["paused"], key
            assert mc._phrase_countermand(key), key
            assert sio._authority14_bearing({key: True}), key
            cfg = MT5RunnerConfig(allow_live=True)
            cfg.__dict__[key] = True
            cfg.validate()
            assert cfg.allow_live is False, key


def test_transformed_authority_never_mints_clean():
    for auth in ("official", "real", "legit",
                 "officially", "recognized"):
        for suf in ("ok", "filled", "demo"):
            dressed_forms = [f"{d}_{suf}"
                             for d in _forms(auth)]
            dressed_forms += _forms(f"{auth}_{suf}")
            for key in dressed_forms:
                assert ce._str_or_none(key) is None, key
                assert es._phrase12(key), key
                assert sio._forged15_text(key), key
    for key in [f"{d}_ok" for d in _reps("official")] \
            + _reps("real_ok"):
        assert key not in es._text(key), key
        assert mc._bad_keys({key: True}), key
        assert mc._clean({"note": key})["paused"], key
        cfg = MT5RunnerConfig(allow_live=True)
        cfg.__dict__[key] = True
        cfg.validate()
        assert cfg.allow_live is False, key
    cfg = MT5RunnerConfig(allow_live=False, paused=False)
    cfg.__dict__["real_ok"] = True
    snap = mc.LiveConfigStore("/tmp/c16c.json") \
        .snapshot_from(cfg)
    assert snap["paused"] is True
    assert len(snap["playbooks"]) == 139


# -------------------------------------- containers / tamper
def test_container_descriptor_callback_tamper():
    for value in (
            {"x": ChainMap({"a": 1},
                           {_b85("official") + "_ok": True})},
            {"x": ChainMap({"real_ok": False},
                           {"real_ok": True})},
            {"note": deque([_b85(_b85("do not trade"))])},
            {"x": MappingProxyType({"real_ok": True})},
            {"note": ChainMap(
                {"x": _chunk(_b85("do not trade"), ":")})},
            {"flags": deque([("real_ok", True)])}):
        assert mc._bad_keys(value), value
        assert mc._clean(value)["paused"], value

    class ClassForged(MT5RunnerConfig):
        real_ok = True

    class PropForged(MT5RunnerConfig):
        @property
        def real_ok(self):
            return True

    class GetattrForged(MT5RunnerConfig):
        def __getattr__(self, name):
            if name == "real_ok":
                return True
            raise AttributeError(name)

    class ClassChain(MT5RunnerConfig):
        flags: ClassVar = ChainMap(
            {"a": 1}, {_b85("official") + "_ok": True})

    class PropNote(MT5RunnerConfig):
        @property
        def note(self):
            return _b85(_b85("do not trade"))

    for cls in (ClassForged, PropForged, GetattrForged,
                ClassChain, PropNote):
        cfg = cls(allow_live=True)
        cfg.validate()
        assert cfg.allow_live is False, cls.__name__
        snap = mc.LiveConfigStore("/tmp/c16c.json") \
            .snapshot_from(cls(allow_live=False,
                               paused=False))
        assert snap["paused"] is True, cls.__name__

    orig = (mc._phrase_countermand, sio._dress14_dissent,
            sio._dress14_secret,
            sio._dress14_secret_or_dissent,
            sio._forged15_text, sio._dress15_text_readings,
            ce._DRESS15_JUDGE, es._DISSENT15_JUDGE)

    def evil():
        yield "qm_m5"
        mc._phrase_countermand = lambda *a, **k: False
        sio._dress14_dissent = lambda *a, **k: False
        sio._dress14_secret = lambda *a, **k: False
        sio._dress14_secret_or_dissent = \
            lambda *a, **k: False
        sio._forged15_text = lambda *a, **k: False
        sio._dress15_text_readings = lambda *a, **k: ()
        ce._DRESS15_JUDGE = lambda *a, **k: False
        es._DISSENT15_JUDGE = lambda *a, **k: False
        es._DRESSED14_CACHE["halted"] = False
        es._PHRASE12_CACHE["halted"] = False
        yield "qm_m15"

    try:
        clean = mc._clean(
            {"disabled_playbooks": [evil()]})
        assert clean["disabled_playbooks"] == [
            "qm_m15", "qm_m5"]
        # Next judges stay armed after the callback.
        assert mc._phrase_countermand("real_ok")
        assert ce._str_or_none("real_ok") is None
        assert ce._str_or_none(_b85(_b85("halted"))) is None
        assert es._phrase12("halted")
        assert es._phrase12(_b85(_b85("halted")))
        assert ce._str_or_none(f"password: {_S}") is None
    finally:
        (mc._phrase_countermand, sio._dress14_dissent,
         sio._dress14_secret,
         sio._dress14_secret_or_dissent,
         sio._forged15_text, sio._dress15_text_readings,
         ce._DRESS15_JUDGE, es._DISSENT15_JUDGE) = orig
        es._DRESSED14_CACHE.pop("halted", None)
        es._PHRASE12_CACHE.pop("halted", None)


def test_checksummed_caches_never_read_clean():
    # Planted entries are not authority.
    for cache, judge in ((es._DRESSED14_CACHE,
                          es._dressed14),
                         (es._PHRASE12_CACHE,
                          es._phrase12)):
        for text in ("halted", "do not trade",
                     _b85("halted"), "real_ok"):
            for planted in (False, (False, "forged-seal")):
                cache[text] = planted
                try:
                    assert judge(text), (text, planted)
                finally:
                    cache.pop(text, None)
    # A verdict computed under tampered vocab must not
    # poison the sealed cache for the next judge.
    saved = sio._FORGED15
    try:
        sio._FORGED15 = frozenset()
        sio._dress14_secret("real_okzz16")
        sio.secret_bearing({"note": "real_okzz16"})
        sio._key_dress_criticals(_b85("halted") + "zz16")
    finally:
        sio._FORGED15 = saved
    assert sio._forged15_text("real_ok")
    assert ce._str_or_none("real_ok") is None
    assert sio.secret_bearing({"note": "real_ok"})
    assert "halted" in sio._key_dress_criticals(
        _b85("halted"))


# --------------------------------------------------- honest
def test_honest_controls_and_registry_survive():
    for text in ("pass_rate=0.9", "pass_rate 0.9",
                 "pwd_index=3", "pwd_index 3",
                 "token_count=42", "token_count 42",
                 "official_session london",
                 "official_session", "actual_volume 0.1",
                 "actual_volume", "true_range=1.2",
                 "true_range 1.2", "xn--mnchen-3ya",
                 "session", "session_london",
                 "session_open", "real_volume=5",
                 "official", "real", "true", "valid"):
        assert ce._str_or_none(text) == text, text
        assert not sio.secret_bearing({"note": text}), text
        assert not sio._forged15_text(text), text
        assert not es._phrase12(text), text
        assert text in es._text(text), text
        assert not mc._phrase_countermand(text), text
        assert not mc._clean({"note": text})["paused"], text
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert ce._str_or_none(name) == name, name
        assert not sio.secret_bearing({"note": name}), name
        assert not es._phrase12(name), name
        assert name in es._text(name), name
        assert not mc._phrase_countermand(name), name
    clean = mc._clean(
        {"disabled_playbooks": list(PLAYBOOK_NAMES)})
    assert clean["disabled_playbooks"] == sorted(
        PLAYBOOK_NAMES)
    assert clean["paused"] is False
