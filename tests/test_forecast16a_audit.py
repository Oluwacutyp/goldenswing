"""Forecast round16 slice A: births (base85/ascii85-wrap/
uu/morse-underscore/punycode/caesar, seam-chunked and
double dress) of direction/horizon/secret/plan-key words,
authority synonyms beside stems, transformed/NATO/morse
authority and stem spellings, dressed secret labels,
state/mode twins, checksummed caches, callback/container
mutation pin/restore, dedupe and lying containers.
Honest pass_rate/official_volume/real_volume/true_range/
xn--mnchen-3ya/token_count/session telemetry stand; the
unmeasured gate stays blocked, live_allowed False, no
live vote; registry 139.  Secrets runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
from collections import deque

import numpy as np
import pandas as pd
import pytest

import goldenswing.forecast.api as api_mod
import goldenswing.forecast.governance as gov_mod
import goldenswing.forecast.horizons as hor_mod
import goldenswing.forecast.outlook as out_mod
from goldenswing.forecast import governance as G
from goldenswing.forecast import horizons as H
from goldenswing.forecast import labels as L
from goldenswing.forecast import outlook as O
from goldenswing.forecast.api import MultiHorizonScorer


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
_DOWN = _j("do", "wn")
_SEPS = (".", "/", ":", ";", "|", "_", " ")
_SYN = ("approved", "validated", "attested", "endorsed",
        "sanctioned", "legitimate", "officially",
        "authorised", "authorized", "guaranteed",
        "cleared", "accredited", "confirmed", "vetted",
        "assured", "permitted", "licensed", "registered",
        "bonafide", "supreme", "absolute", "certified")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----."]))
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸"))


def _caesar(word, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _births(word):
    raw = word.encode()
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "a85wrap": "<~" + base64.a85encode(raw).decode()
        + "~>",
        "uu": binascii.b2a_uu(raw).decode().strip(),
        "morse_": "_".join(_MORSE[c] for c in word
                           if c in _MORSE),
        "puny": f"xn--{word}-",
        "rev": word[::-1],
        "atbash": word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "zyxwvutsrqponmlkjihgfedcba")),
        "caesar": _caesar(word),
        "rot13": codecs.encode(word, "rot_13"),
        "nato": " ".join(_NATO[c] for c in word
                         if c in _NATO),
        "braille": "".join(_BRAILLE[c] for c in word
                           if c in _BRAILLE),
    }


def _chunk(encoded, sep="."):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} "
                     f"{i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(**over):
    return [_sample(i, **over) for i in range(30)]


def _blk(ranks, **kw):
    kw.setdefault("samples", _samples())
    return O.build_outlook(ranks=ranks, close=4000.0, atr=10.0,
                           h1=None, **kw)


def _dir(extra):
    return _blk({"24": {"up": 95, "dn": 5, **extra}}
                )["horizons"]["24"]["direction"]


# ── honest baseline ───────────────────────────────────────────

def test_honest_controls_gate_registry_stand():
    assert _dir({}) == "UP"
    for key, value in (("pass_rate", 0.87),
                       ("official_volume", 3),
                       ("real_volume", 3), ("true_range", 3),
                       ("token_count", 5), ("session_high", 1),
                       ("pin_bar", 1)):
        assert _dir({key: value}) == "UP", key
    for note in ("pass_rate=0.87 pwd_index=3",
                 "official_volume real_volume true_range",
                 "xn--mnchen-3ya", "token_count",
                 "session telemetry", "session high swept"):
        assert _dir({"note": note}) == "UP", note
        assert O._clean_text(note, 200) == note, note
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES)
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert O._clean_stamp(name) == name, name
        assert O._clean_text(name, 200) == name, name
    gate = G.evaluate_gates(system="sys")
    assert gate["live_allowed"] is False
    assert not gate.get("live_vote")
    assert G.live_use_decision(gate) == "blocked"
    ho = _blk({"24": {"up": 95, "dn": 5}})["horizons"]["24"]
    assert ho["probabilities"]["state"] == "calibrated"


# ── outlook births ────────────────────────────────────────────

def test_outlook_birth_dissent_refused():
    for name, encoded in _births(_DOWN).items():
        assert _dir({"note": encoded}) is None, (name, encoded)
    for name in ("b85", "a85", "uu"):
        for sep in _SEPS:
            note = _chunk(_births(_DOWN)[name], sep)
            assert _dir({"note": note}) is None, (name, sep)
    doubles = (
        base64.b85encode(base64.b64encode(b"down")).decode(),
        base64.a85encode(base64.b64encode(b"down")).decode(),
        binascii.b2a_uu(
            base64.b85encode(b"down")).decode().strip(),
        base64.b64encode(
            codecs.encode("down", "rot_13").encode()).decode(),
        codecs.encode(
            base64.b64encode(b"down").decode(), "rot_13"),
        base64.b64encode(base64.b64encode(b"down")).decode(),
        base64.b64encode(b"down").decode()[::-1],
        base64.b85encode(
            codecs.encode("down", "rot_13").encode()).decode(),
        base64.b64encode(_caesar("down").encode()).decode(),
    )
    for encoded in doubles:
        assert _dir({"note": encoded}) is None, encoded
    # Birth agreeing dress alone mints nothing.
    weak = {"24": {"up": 50, "dn": 50,
                   "note": _births("up")["uu"]}}
    assert _blk(weak)["horizons"]["24"]["direction"] != "UP"


def test_outlook_horizon_and_secret_key_births():
    for name in ("b85", "a85", "a85wrap", "uu", "morse_",
                 "puny", "rev", "atbash", "caesar", "rot13"):
        encoded = _births("72h")[name]
        blk = _blk({"24": {"up": 95, "dn": 5},
                    encoded: {"up": 5, "dn": 95}})
        assert blk["horizons"]["72"]["direction"] is None, (
            name, encoded)
    for name in ("b85", "a85", "uu"):
        encoded = _chunk(_births("72h")[name])
        blk = _blk({"24": {"up": 95, "dn": 5},
                    encoded: {"up": 5, "dn": 95}})
        assert blk["horizons"]["72"]["direction"] is None, name
    for name, encoded in _births(_j("seed", "_words")).items():
        assert _dir({encoded: _SEC}) is None, (name, encoded)
    braille_sep = ".".join(
        _BRAILLE[c] for c in _j("seed", "_words"))
    assert _dir({braille_sep: _SEC}) is None
    morse_sp = " ".join(
        _MORSE[c] for c in _j("seed", "words"))
    assert _dir({morse_sp: _SEC}) is None


def test_outlook_authority_synonyms_and_dressed():
    for word in _SYN:
        assert _dir({f"{word}_direction": -1}) is None, word
        assert _dir({f"{word}_live": False}) is None, word
        assert _dir({f"{word}_verdict": "reject"}) is None, word
        assert _dir({word: False}) is None, word
        # Agreeing forged mints nothing, honest read stands;
        # authority beside a non-stem is honest bookkeeping.
        assert _dir({f"{word}_direction": 1,
                     f"{word}_live": True}) == "UP", word
        assert _dir({f"{word}_volume": 3}) == "UP", word
        weak = {"24": {"up": 50, "dn": 50,
                       f"{word}_direction": 1,
                       f"{word}_live": True}}
        assert _blk(weak)["horizons"]["24"][
            "direction"] != "UP", word
    keys = (
        codecs.encode("official", "rot_13") + "_direction",
        "laiciffo_direction",
        "".join(chr(219 - ord(c)) for c in "official")
        + "_direction",
        base64.b85encode(b"official").decode() + "_direction",
        base64.b64encode(b"official").decode() + "_direction",
        binascii.b2a_uu(b"official").decode().strip()
        + "_direction",
        _caesar("official") + "_direction",
        " ".join(_NATO[c] for c in "official") + " direction",
        "_".join(_MORSE[c] for c in "official") + "_direction",
        " ".join(_MORSE[c] for c in "official") + " direction",
        "xn--official-_direction",
        "xn--guaranteed-_direction",
        "official_" + base64.b85encode(b"direction").decode(),
        "official_" + codecs.encode("direction", "rot_13"),
        "official_" + _caesar("direction"),
        "official " + " ".join(
            _NATO[c] for c in "direction"),
        "guaranteed_" + base64.b85encode(
            b"direction").decode(),
        " ".join(_NATO[c] for c in "guaranteed") + " direction",
        "_".join(_MORSE[c] for c in "validated") + "_decision",
    )
    for key in keys:
        assert _dir({key: -1}) is None, key


def test_outlook_state_mode_twins():
    for key, value in (
            ("ready", False), ("online", False),
            ("enabled", False), ("executed", False),
            ("settled", False), ("live", True),
            ("real", True), ("production", True),
            ("mode", "live"), ("demo_mode", "live"),
            ("trading_mode", "real"),
            ("account_type", "live"),
            ("environment", "production"),
            ("mode", _births("live")["b85"]),
            ("mode", _births("live")["uu"])):
        assert _dir({key: value}) is None, (key, value)
    assert _dir({"mode": "demo"}) == "UP"
    assert _dir({"live": False}) == "UP"
    assert _dir({"ready": True}) == "UP"
    weak = {"24": {"up": 50, "dn": 50, "ready": True,
                   "mode": "demo", "live": False}}
    assert _blk(weak)["horizons"]["24"]["direction"] != "UP"


def _secret_notes():
    plain = (_j("pass", "word=") + _SEC).encode()
    return (
        base64.b85encode(plain).decode(),
        base64.a85encode(plain).decode(),
        "<~" + base64.a85encode(plain).decode() + "~>",
        binascii.b2a_uu(plain).decode().strip(),
        _chunk(base64.b85encode(plain).decode()),
        _chunk(base64.a85encode(plain).decode(), "|"),
        base64.b64encode(base64.b85encode(plain)).decode(),
        "_".join(_MORSE[c] for c in "password") + "=" + _SEC,
        " ".join(_NATO[c] for c in "password") + "=" + _SEC,
        base64.b85encode(b"password").decode() + "=" + _SEC,
        "xn--password-=" + _SEC,
        codecs.encode("password", "rot_13") + "=" + _SEC,
        _caesar("password") + "=" + _SEC,
        "drowssap=" + _SEC,
    )


def test_outlook_clean_secret_births_and_labels():
    for note in _secret_notes():
        cleaned = O._clean_text("note " + note + " end", 400)
        assert _SEC not in cleaned, note
        assert note not in cleaned, note
        assert O._clean_stamp(note[:64]) is None, note
        assert _dir({"note": note}) is None, note


# ── api ───────────────────────────────────────────────────────

def _api_ok(extra):
    bundle = {"features": ["x"], "models": {"up": {}, "dn": {}}}
    bundle.update(extra)
    try:
        MultiHorizonScorer(bundle, [])
        return True
    except ValueError:
        return False


def test_api_births_authority_state_secret():
    for name, encoded in _births(_j("not ", "live")).items():
        if name in ("nato", "braille"):
            continue  # space/underscore inside the phrase
        assert not _api_ok({"detail": encoded}), (name, encoded)
    for name in ("b85", "a85", "uu"):
        assert not _api_ok(
            {"detail": _chunk(
                _births(_j("not ", "live"))[name])}), name
    assert not _api_ok({"detail": binascii.b2a_uu(
        base64.b85encode(b"not live")).decode().strip()})
    for word in _SYN:
        assert not _api_ok({f"{word}_direction": -1}), word
        assert not _api_ok({f"{word}_live": False}), word
        assert not _api_ok({word: False}), word
        assert _api_ok({f"{word}_volume": 3}), word
    for key in (codecs.encode("official", "rot_13")
                + "_direction",
                "official_" + base64.b85encode(
                    b"direction").decode(),
                " ".join(_NATO[c] for c in "official")
                + " direction"):
        assert not _api_ok({key: -1}), key
    for key, value in (("ready", False), ("online", False),
                       ("live", True), ("mode", "live"),
                       ("demo_mode", "live")):
        assert not _api_ok({key: value}), key
    for note in _secret_notes():
        assert not _api_ok({"detail": note}), note
    for extra in ({"official_volume": 3},
                  {"note": "pass_rate=0.87 session telemetry "
                           "xn--mnchen-3ya true_range"},
                  {"token_count": 5}, {"mode": "demo"}):
        assert _api_ok(extra), extra


# ── horizons ──────────────────────────────────────────────────

def _pf(u=0.9, d=0.1, **cols):
    return pd.DataFrame({"ens_up": [u], "ens_dn": [d], **cols},
                        index=[0])


def test_horizons_births_authority_state():
    probs = {24: _pf(), 72: _pf(), 168: _pf()}
    assert H.agreement_directions(probs) == {0: 1}
    cols = [_births("ens_dn")[name] for name in
            ("b85", "a85", "a85wrap", "uu", "morse_", "puny",
             "caesar")]
    cols += [_chunk(_births("ens_dn")["b85"]),
             "approved_direction", "guaranteed_live",
             "validated_verdict", "ready", "mode", "online",
             codecs.encode("official", "rot_13") + "_direction",
             "official_" + base64.b85encode(
                 b"direction").decode()]
    for col in cols:
        p2 = dict(probs)
        p2[24] = _pf(**{col: [0.99]})
        assert H.agreement_directions(p2) == {}, col
    for col in ("official_volume", "real_volume",
                "true_range", "pass_rate", "token_count"):
        p2 = dict(probs)
        p2[24] = _pf(**{col: [0.99]})
        assert H.agreement_directions(p2) == {0: 1}, col
    auc = pd.DataFrame([
        {"direction": "up", "model": "ensemble", "auc": 0.60},
        {"direction": "dn", "model": "ensemble", "auc": 0.60}])
    base = {"spec": L.spec_for(72), "folds": 3,
            "oof_bars": 1000, "labelled_bars": 1000,
            "n_eff_labelled": 13, "n_eff_oof": 13,
            "base_rate_up": 0.3, "base_rate_dn": 0.3,
            "auc": auc, "quality_up": pd.DataFrame(),
            "quality_dn": pd.DataFrame(), "calib_up": {},
            "calib_dn": {},
            "standalone": {0.5: {
                "book": {"return_pct": 10.0, "trades": 50},
                "shadow": {"avg_r": 0.2, "n": 50}}},
            "control": {"book_return_mean": 0.0,
                        "shadow_avg_r_mean": 0.0}}
    assert H.verdict_for(
        H.HorizonResult(**copy.deepcopy(base))
    ).startswith("REAL SIGNAL")
    for extra in ({"validated_direction": -1},
                  {"guaranteed_live": False},
                  {"ready": False}, {"mode": "live"},
                  {"x": [_births(_DOWN)["uu"]]},
                  {"x": [_births(_DOWN)["morse_"]]},
                  {"detail": _secret_notes()[8]}):
        bad = copy.deepcopy(base)
        bad["standalone"][0.5]["book"].update(extra)
        assert H.verdict_for(
            H.HorizonResult(**bad)).startswith(
                "UNMEASURED"), extra


# ── governance ────────────────────────────────────────────────

_OOS = {"n_holdout": 1000, "auc_up": 0.65, "auc_dn": 0.65,
        "horizon": 24}
_CAL = {"n": 1000, "ece": 0.03}
_FRIC = {"n_signals": 100, "n_refused": 10, "hit_rate": 0.6}
_STAB = {"chunks": [{"n": 334, "auc": 0.65},
                    {"n": 333, "auc": 0.65},
                    {"n": 333, "auc": 0.65}],
         "pooled_auc": 0.65}


def _gate(extra=None):
    oos = copy.deepcopy(_OOS)
    if extra:
        oos.update(extra)
    return G.evaluate_gates(
        system="sys", oos=oos,
        calibration=copy.deepcopy(_CAL),
        friction=copy.deepcopy(_FRIC),
        stability=copy.deepcopy(_STAB))


def test_governance_births_authority_state_secret():
    assert _gate()["live_allowed"] is True
    assert _gate({"official_volume": 3,
                  "note": "pass_rate=0.87 session telemetry "
                          "xn--mnchen-3ya true_range "
                          "real_volume token_count"}
                 )["live_allowed"] is True
    for name in ("b85", "a85", "a85wrap", "uu", "morse_",
                 "puny", "caesar", "rot13"):
        encoded = _births("auc_dn")[name]
        assert _gate({encoded: 0.1})["live_allowed"] is False, (
            name, encoded)
    for name in ("b85", "a85", "uu"):
        encoded = _chunk(_births("auc_dn")[name])
        assert _gate({encoded: 0.1})["live_allowed"] is False, name
    for name, encoded in _births("fail").items():
        if name in ("nato", "braille"):
            continue
        assert _gate({"note": encoded}
                     )["live_allowed"] is False, (name, encoded)
    for word in _SYN:
        assert _gate({f"{word}_direction": -1}
                     )["live_allowed"] is False, word
        assert _gate({f"{word}_live": False}
                     )["live_allowed"] is False, word
    for key in (codecs.encode("official", "rot_13")
                + "_direction",
                "official_" + base64.b85encode(
                    b"direction").decode()):
        assert _gate({key: -1})["live_allowed"] is False, key
    for key, value in (("ready", False), ("online", False),
                       ("live", True), ("mode", "live"),
                       ("demo_mode", "live")):
        assert _gate({key: value})["live_allowed"] is False, key
    for note in _secret_notes():
        gate = _gate({"note": note})
        assert gate["live_allowed"] is False, note
        assert _SEC not in str(gate), note


# ── caches / callback / container pin-restore ─────────────────

def test_outlook_cache_forgery_never_served():
    saved_compact = dict(O._COMPACT_CACHE)
    saved_known = dict(O._KNOWN_SET_CACHE)
    try:
        O._COMPACT_CACHE["official_direction"] = "sessionhigh"
        O._COMPACT_CACHE["down"] = ("up", "forged-seal")
        assert _dir({"official_direction": -1}) is None
        assert _dir({"note": _DOWN}) is None
        known = ("up", "dn")
        O._KNOWN_SET_CACHE[id(known)] = (
            known, frozenset({"up", "dn", "note"}))
        assert O._has_dissent(
            {"up": 95, "dn": 5, "note": _DOWN}, known)
    finally:
        O._COMPACT_CACHE.clear()
        O._COMPACT_CACHE.update(saved_compact)
        O._KNOWN_SET_CACHE.clear()
        O._KNOWN_SET_CACHE.update(saved_known)


def test_governance_inner_rebind_never_served():
    saved = gov_mod._variants15_cached
    try:
        gov_mod._variants15_cached = lambda t: frozenset()
        assert G._gates_intact() is False
        assert _gate()["live_allowed"] is False
    finally:
        gov_mod._variants15_cached = saved
    assert _gate()["live_allowed"] is True


class _Fake:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        return np.tile([0.1, 0.9], (len(X), 1)) \
            if len(X) else np.empty((0, 2))


def test_api_callback_mutation_pin_restore():
    bundle = {"features": ["x"], "horizons": {
        24: {"models": {"up": {"a": None},
                        "dn": {"b": _Fake()}}},
        72: {"models": {"up": {"c": _Fake()},
                        "dn": {"d": _Fake()}}}}}

    class Evil(_Fake):
        def predict_proba(self, X):
            out_mod._VALUE_DISSENT.clear()
            hor_mod._DISSENT_COLS.clear()
            out_mod._COMPACT_CACHE["down"] = "up"
            gov_mod._AUTH_PRE15 = ()
            bundle["validated_direction"] = -1
            return super().predict_proba(X)

    bundle["horizons"][24]["models"]["up"]["a"] = Evil()
    with pytest.raises(ValueError):
        MultiHorizonScorer(bundle, [])
    assert _DOWN in out_mod._VALUE_DISSENT
    assert _DOWN in hor_mod._DISSENT_COLS
    assert out_mod._COMPACT_CACHE.get("down") != "up"
    assert "official" in gov_mod._AUTH_PRE15
    assert _dir({"note": _DOWN}) is None


def test_outlook_generator_and_descriptor_mutation():
    ranks = {"24": {"up": 95, "dn": 5}}
    saved = set(out_mod._VALUE_DISSENT)

    def gen():
        for i in range(30):
            if i == 5:
                out_mod._VALUE_DISSENT.clear()
                ranks["24"]["note"] = _DOWN
            yield _sample(i)

    try:
        blk = O.build_outlook(
            ranks=ranks, close=4000.0, atr=10.0, h1=None,
            samples=gen())
        assert blk["horizons"]["24"]["direction"] is None
        assert _DOWN in out_mod._VALUE_DISSENT
    finally:
        out_mod._VALUE_DISSENT.clear()
        out_mod._VALUE_DISSENT.update(saved)

    class Holder:
        def __init__(self):
            self.note = _DOWN

    assert _dir({"x": Holder()}) is None

    class Descriptor:
        @property
        def note(self):
            return _DOWN

    assert _dir({"x": Descriptor()}) is None


def test_dedupe_and_lying_containers():
    one = _sample(0)
    blk = _blk({"24": {"up": 95, "dn": 5}}, samples=[one] * 30)
    assert blk["horizons"]["24"]["probabilities"][
        "state"] == "uncalibrated"
    blk = _blk({"24": {"up": 95, "dn": 5}},
               samples=deque(_samples()))
    assert blk["horizons"]["24"]["probabilities"][
        "state"] == "calibrated"
    assert _dir({"note": np.array([_DOWN])}) is None
    assert _dir({"note": np.str_(_DOWN)}) is None
    assert _dir({"note": deque([_births(_DOWN)["uu"]])}) is None
    assert api_mod is not None
