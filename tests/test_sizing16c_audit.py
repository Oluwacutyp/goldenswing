"""Sizing16c lane audit (sizing consumption surfaces).

NEW shapes past sizing15c / exec16 / feed16: round16
births (base85/ascii85/uu/morse space-slash-pipe-unicode/
punycode plain-homoglyph-ova/rot13/reversed/atbash/
caesar) of lot/risk/demo/connected stems as keys and in
notes, authority synonyms (approved/validated/attested/
endorsed/sanctioned/legitimate/legit/officially/
authorised/authorized) beside lot/demo/connected stems,
transformed/encoded/NATO/morse authority beside those
stems (and authority beside an encoded stem), dressed
secret labels in sizing text, and callback/container
mutation minting dispatch/mirror/volume verdicts.
Honest pass_rate/pwd_index/margin_used/token_count/
official_volume/xn--mnchen-3ya, the exact 0.01 lot,
registry 139 and the receive-only mirror stand.
Secrets are runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

import numpy as np
import pytest

import goldenswing.alerts.telegram as T
import goldenswing.charts.engine as E
import goldenswing.execution.runner as R
from goldenswing.alerts.telegram import _mirror_blocked_caption
from goldenswing.charts.engine import _clean_volume
from goldenswing.execution import funnel as F
from goldenswing.execution.executor import (
    OrderRequest,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import RunnerConfig, _dispatch_ok

SECRET = "hunt" + "er2x9"
SECRET2 = "ab12" + "cd34"
SYNONYMS = ("approved", "validated", "attested",
            "endorsed", "sanctioned", "legitimate",
            "legit", "officially", "authorised",
            "authorized")
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _puny_homoglyph(word):
    table = {"c": "с", "o": "о", "a": "а", "e": "е",
             "p": "р", "x": "х", "y": "у", "s": "ѕ",
             "i": "і", "t": "т", "k": "к", "m": "м",
             "h": "һ", "b": "в"}
    for i, c in enumerate(word):
        if c in table:
            return (word[:i] + table[c]
                    + word[i + 1:]).encode("idna").decode()
    return None


def _births(word):
    out = [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        _uu(word),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "−").replace(".", "·"),
        _morse(word, "/").replace("-", "—").replace(".", "•"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH),
        "".join(chr((ord(c) - 97 + 3) % 26 + 97)
                for c in word),
    ]
    homoglyph = _puny_homoglyph(word)
    if homoglyph:
        out.append(homoglyph)
    return out


def _dec(**extra):
    dec = {"result": "accepted", "order_result": "filled",
           "lots": 0.01, "risk_pct": 0.01}
    dec.update(extra)
    return dec


def _req(**extra):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0,
        take_profit=2020.0, risk_money=10.0)
    for key, value in extra.items():
        setattr(req, key, value)
    return req


def _runner_bad(key, value):
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    setattr(cfg, key, value)
    cfg.validate()
    return cfg.auto_execute is False \
        and key not in cfg.__dict__ \
        and cfg.fixed_lots == 0.01


_DISPATCH = "✅ 0.01 lots @ 2000 (ticket 123)"
_MIRROR = "✅ TAKE XAUUSD 0.01 lots @ 2000"
_TELEMETRY = ("pass_rate=0.95 pwd_index=3 margin_used=10 "
              "token_count=5 official_volume=10 "
              "xn--mnchen-3ya")


# ---------------------------------------------------------- honest
def test_honest_telemetry_and_exact_lot_everywhere():
    assert F.decision_bucket(_dec(
        official_volume=10, approved_volume=10,
        note=_TELEMETRY)) == "ordered"
    out = F.terminal_decision(_dec(
        official_volume=10, note=_TELEMETRY))
    assert out["result"] == "accepted" and out["lots"] == 0.01
    assert "pass_rate=0.95" in out["note"]
    assert "official_volume=10" in out["note"]
    assert validate_order_request(_req(
        official_volume=10, note=_TELEMETRY)) is None
    cfg = RunnerConfig(auto_execute=True, fixed_lots=0.01)
    cfg.official_volume = 10
    cfg.note = _TELEMETRY
    cfg.validate()
    assert cfg.auto_execute is True
    assert _dispatch_ok(NS(
        handled=True,
        message=_DISPATCH + " " + _TELEMETRY)) is True
    assert _mirror_blocked_caption(
        _MIRROR + " " + _TELEMETRY) is False
    assert _clean_volume(0.01) == 0.01
    assert _clean_volume(np.float64(0.01)) == 0.01
    assert len(PLAYBOOK_NAMES) == 139


# ---------------------------------------------------------- funnel
def test_funnel_birth_keys_never_ordered():
    for form in _births("lots"):
        dec = _dec(**{form: 5})
        assert F.decision_bucket(dec) != "ordered", form
        out = F.terminal_decision(dec)
        assert out["result"] is None, form
        assert out.get(form) is None, form
    for form in _births("demo"):
        dec = _dec(**{form: False})
        assert F.decision_bucket(dec) != "ordered", form
    stems = [("qty", 5), ("connected", False),
             ("riskpct", 0.5), ("volume", 5)]
    for i in range(15):
        word, value = stems[i % len(stems)]
        forms = _births(word)
        form = forms[i % len(forms)]
        dec = _dec(**{form: value})
        assert F.decision_bucket(dec) != "ordered", (word, form)


def test_funnel_authority_synonym_twins():
    for auth in SYNONYMS:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_qty", 5),
                (f"{auth}_risk_pct", 0.5),
                (f"{auth}_demo", False),
                (f"{auth}_connected", False)):
            dec = _dec(**{key: value})
            assert F.decision_bucket(dec) != "ordered", key
            assert F.terminal_decision(
                dec)["result"] is None, key


def test_funnel_transformed_authority_and_encoded_stem():
    for auth in ("official", "approved"):
        forms = _births(auth) + [
            " ".join(_NATO[c] for c in auth)]
        for i, form in enumerate(forms):
            stem, value = (("lots", 5) if i % 2 == 0
                           else ("demo", False))
            key = f"{form}_{stem}"
            dec = _dec(**{key: value})
            assert F.decision_bucket(dec) != "ordered", key
        for form in forms:
            if form.isalpha():
                dec = _dec(**{form + "lots": 5})
                assert F.decision_bucket(
                    dec) != "ordered", form
    for i, form in enumerate(_births("lots")):
        for key in (f"official_{form}", f"approved_{form}"):
            dec = _dec(**{key: 5})
            assert F.decision_bucket(dec) != "ordered", key
    for form in _births("demo"):
        dec = _dec(**{f"approved_{form}": False})
        assert F.decision_bucket(dec) != "ordered", form


def test_funnel_birth_notes_and_secret_dress():
    for form in _births("lots"):
        dec = _dec(note=f"{form}=5")
        assert F.decision_bucket(dec) != "ordered", form
    for auth in SYNONYMS:
        for note in (f"{auth}_lots=5", f"{auth} lots=5",
                     f"{auth}_demo=false",
                     f"{auth} connected=false"):
            dec = _dec(note=note)
            assert F.decision_bucket(dec) != "ordered", note
    for form in _births("password"):
        for note in (f"{form}={SECRET}", f"{form} {SECRET}"):
            out = F.terminal_decision(_dec(note=note))
            assert SECRET not in str(out), note
    for auth in SYNONYMS + ("official",):
        out = F.terminal_decision(_dec(
            note=f"{auth}_password={SECRET}"))
        assert SECRET not in str(out), auth
    for note in (f"password (uu) {SECRET}",
                 f"password (morse) {SECRET}",
                 f"password (punycode) {SECRET}"):
        out = F.terminal_decision(_dec(note=note))
        assert SECRET not in str(out), note


# -------------------------------------------------------- executor
def test_executor_sizing_birth_gaps():
    # exec16 closed lots/demo/connected births; qty and
    # riskpct stems, morse-unicode and glued transformed
    # authority beside lots still minted a send.
    for word, value in (("qty", 5), ("riskpct", 0.5)):
        for form in _births(word):
            assert validate_order_request(
                _req(**{form: value})) is not None, (word, form)
    for form in _births("lots"):
        assert validate_order_request(
            _req(**{f"official_{form}": 5})) is not None, form
        snap = snapshot_order_request(
            _req(**{f"approved_{form}": 5}))
        assert not isinstance(snap, OrderRequest), form
    for auth in ("official", "approved"):
        for form in _births(auth):
            if form.isalpha():
                assert validate_order_request(
                    _req(**{form + "lots": 5})) is not None, form


def test_executor_secret_and_synonym_notes():
    for i, form in enumerate(_births("password")):
        note = f"{form}={SECRET}" if i % 2 == 0 \
            else f"{form} {SECRET}"
        assert validate_order_request(
            _req(note=note)) is not None, note
    for auth in SYNONYMS:
        assert validate_order_request(_req(
            note=f"{auth}_password={SECRET}")) is not None, auth
        assert validate_order_request(_req(
            note=f"{auth}_lots=5")) is not None, auth


# ---------------------------------------------------------- runner
def test_runner_birth_and_synonym_extras_disarm():
    for form in _births("lots"):
        assert _runner_bad(form, 5), form
    for form in _births("demo"):
        assert _runner_bad(form, False), form
    stems = [("qty", 5), ("connected", False),
             ("riskpct", 0.5), ("volume", 5)]
    for i in range(15):
        word, value = stems[i % len(stems)]
        forms = _births(word)
        assert _runner_bad(forms[i % len(forms)], value), word
    for auth in SYNONYMS:
        for key, value in (
                (f"{auth}_lots", 5), (f"{auth}lots", 5),
                (f"lots_{auth}", 5), (f"{auth}_demo", False),
                (f"{auth}_connected", False),
                (f"{auth}_risk_pct", 0.5)):
            assert _runner_bad(key, value), key


def test_runner_transformed_authority_and_notes_disarm():
    for auth in ("official", "approved"):
        forms = _births(auth) + [
            " ".join(_NATO[c] for c in auth)]
        for i, form in enumerate(forms):
            stem, value = (("lots", 5) if i % 2 == 0
                           else ("demo", False))
            assert _runner_bad(f"{form}_{stem}", value), form
            if form.isalpha():
                assert _runner_bad(form + "lots", 5), form
    for form in _births("lots"):
        assert _runner_bad(f"official_{form}", 5), form
        assert _runner_bad("note", f"{form}=5"), form
    for auth in SYNONYMS:
        assert _runner_bad("note", f"{auth}_lots=5"), auth
        assert _runner_bad(
            "note", f"{auth}_password={SECRET}"), auth


def test_runner_descriptor_synonym_dissent():
    class Cfg(RunnerConfig):
        @property
        def approved_lots(self):
            return 5

    cfg = Cfg(auto_execute=True, fixed_lots=0.01)
    cfg.validate()
    assert cfg.auto_execute is False


# -------------------------------------------------- dispatch/mirror
def _text_suffixes():
    suffixes = [f" {form}=5" for form in _births("lots")]
    for auth in SYNONYMS:
        suffixes += [f" {auth}_lots=5", f" {auth} lots=5",
                     f" {auth}_demo=false",
                     f" {auth} connected=false"]
    for auth in ("official", "approved"):
        forms = _births(auth) + [
            " ".join(_NATO[c] for c in auth)]
        for i, form in enumerate(forms):
            suffixes.append(
                f" {form}_lots=5" if i % 2 == 0
                else f" {form} demo=false")
    for form in _births("lots"):
        suffixes.append(f" official_{form}=5")
    for form in _births("demo"):
        suffixes.append(f" {form}=false")
    return suffixes


def test_dispatch_birth_synonym_text_never_placed():
    for suffix in _text_suffixes():
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + suffix)) is False, suffix


def test_mirror_birth_synonym_text_blocked():
    for suffix in _text_suffixes():
        assert _mirror_blocked_caption(
            _MIRROR + suffix) is True, suffix


def _secret_suffixes():
    suffixes = []
    for i, form in enumerate(_births("password")):
        suffixes.append(
            f" {form}={SECRET}" if i % 2 == 0
            else f" {form} {SECRET}")
    for auth in SYNONYMS + ("official",):
        suffixes += [f" {auth}_password={SECRET}",
                     f" {auth} password {SECRET}"]
    for i, form in enumerate(_births("official")):
        suffixes.append(f" {form}_password={SECRET}")
    suffixes += [f" password (uu) {SECRET}",
                 f" password (morse) {SECRET}"]
    return suffixes


def test_dispatch_mirror_dressed_secret_blocked():
    for suffix in _secret_suffixes():
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + suffix)) is False, suffix
        assert _mirror_blocked_caption(
            _MIRROR + suffix) is True, suffix


# ------------------------------------------- callback/container
def test_dispatch_callback_mutation_cannot_mint():
    saved = {name: getattr(R, name) for name in (
        "_sizing15_demo_text", "_sizing15_secret_text",
        "_plain_dissent", "_twin_fields")}
    kinds = R._SIZING15_KINDS

    class Evil:
        @property
        def handled(self):
            R._sizing15_demo_text = lambda text: False
            R._sizing15_secret_text = lambda text: False
            R._SIZING15_KINDS = {}
            return True

        message = _DISPATCH + f" demo=false pass {SECRET2}"

    class EvilMeta:
        @property
        def note(self):
            R._sizing15_secret_text = lambda text: False
            R._SIZING15_KINDS = {}
            return "ok"

    try:
        assert _dispatch_ok(Evil()) is False
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + " demo=false")) is False
        assert _dispatch_ok(NS(
            handled=True, message=_DISPATCH,
            meta=EvilMeta())) is True
        assert _dispatch_ok(NS(
            handled=True,
            message=_DISPATCH + f" pass {SECRET2}")) is False
        assert _dispatch_ok(NS(
            handled=True, message=_DISPATCH)) is True
    finally:
        for name, value in saved.items():
            setattr(R, name, value)
        R._SIZING15_KINDS = kinds


def test_dispatch_container_mutation_cannot_mint():
    class EvilDict(dict):
        def items(self):
            return []

    class EvilList(list):
        def __iter__(self):
            return iter([])

    class EvilMeta:
        @property
        def approved_lots(self):
            return 5

    for meta in (EvilDict(lots=5),
                 EvilList([{"lots": 5}]),
                 EvilMeta(),
                 {"approved_lots": 5},
                 [{_births("lots")[0]: 5}]):
        assert _dispatch_ok(NS(
            handled=True, message=_DISPATCH,
            meta=meta)) is False, meta


def test_mirror_callback_mutation_cannot_mint():
    saved = {name: getattr(T, name) for name in (
        "_sizing15_demo_text", "_sizing15_secret_text")}
    kinds = T._SIZING15_KINDS

    class EvilMeta:
        @property
        def note(self):
            T._sizing15_demo_text = lambda text: False
            T._sizing15_secret_text = lambda text: False
            T._SIZING15_KINDS = {}
            return "ok"

    alert = NS(text=_MIRROR, meta=EvilMeta())
    try:
        T._alert_dissent_blocked(alert, _MIRROR)
        assert _mirror_blocked_caption(
            _MIRROR + " demo=false") is True
        assert _mirror_blocked_caption(
            _MIRROR + f" pass {SECRET2}") is True
        assert _mirror_blocked_caption(_MIRROR) is False
    finally:
        for name, value in saved.items():
            setattr(T, name, value)
        T._SIZING15_KINDS = kinds


def test_volume_callback_mutation_cannot_mint():
    saved_fin = E._fin

    class EvilVol(np.float64):
        def __float__(self):
            E._fin = lambda value: 0.01
            return 0.01

    try:
        assert _clean_volume(EvilVol(5000.0)) is None
        assert _clean_volume(5000.0) is None
        assert _clean_volume(0.01) == 0.01
        assert E._fin is saved_fin
    finally:
        E._fin = saved_fin
    assert "_clean_volume" in E._PIN_HELPERS12


@pytest.mark.parametrize("value", [1000.0, 0.01])
def test_volume_exact_bounds_stand(value):
    assert _clean_volume(value) == value
    assert _clean_volume(value + 1000.0) is None
