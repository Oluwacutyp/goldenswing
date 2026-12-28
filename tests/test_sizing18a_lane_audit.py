"""Sizing round18 slice A audit: Kelly / spec / min-lot.

Probed on 7c37b6a7 (probe A RED): stem forms served
890, authority served 1548, secrets 19/19.  Mixed and
varying-width seams, chunk-reversed, transform-of-
encoded, qp/hex-pair/codepoint groups, doubled/
skeleton/pig-latin/letter-spaced, morse new
separators and the underscore code, punycode
homoglyphs, authority-18 synonyms (decreed..bonded)
beside sizing stems in either order, transformed
authority, authority beside a dressed stem, bare
authority-18 and dressed secret labels minted size /
rendered accept / leaked.  Honest pass_rate /
pwd_index / token_count / true_range / real/official/
sealed/decreed volume / sworn_session /
guaranteed_range / decreed_envelope /
registered_agent / xn--mnchen-3ya / session_open,
all authority-18 volume counters, coherent twins,
all 139 registry names and honest Kelly/min-lot
sizing serve.  Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.live import min_lot as ML
from goldenswing.live import sizing as SZ
from goldenswing.live.min_lot import (
    describe_min_lot,
    evaluate_min_lot,
)
from goldenswing.live.sizing import kelly_fraction, size_for_risk

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "decreed_volume": 10,
    "sworn_session": 1, "guaranteed_range": 5.0,
    "decreed_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "margin_used": 10.0}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=(",", ";", "|"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = [",", ";", "|", "~"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else
        chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(
        w.encode()).decode(),
    "a85": lambda w: base64.a85encode(
        w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}


def _forms(stem):
    """Round18 dress (sizing18): mixed/varying seams,
    chunk-reversed, transform-of-encoded, qp/hex-pair/
    codepoint groups, doubled/skeleton/pig-latin/
    letter-spaced, morse new separators + underscore
    code, punycode homoglyph."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body), _mixed(body, width=3),
                _mixed(body, ("~", "*", "#")),
                _mixed(body, ("/", ":", ".")),
                _mixed_width(body),
                ",".join(_chunk(body).split(",")[::-1])]
        out += [_chunk(body, sep) for sep in "~*#"]
    body = _ENC["b64"](stem)
    out += [_caesar(body), body.translate(_ATB),
            body[::-1],
            codecs.encode(_ENC["b85"](stem), "rot_13"),
            _rot47(body), _caesar(_ENC["hex"](stem)),
            "".join(f"={ord(c):02x}" for c in stem),
            ":".join(f"{ord(c):02x}" for c in stem),
            "-".join(f"{ord(c):02x}" for c in stem),
            "0x" + _ENC["hex"](stem),
            " ".join(str(ord(c)) for c in stem),
            ",".join(str(ord(c)) for c in stem),
            " ".join(f"{ord(c):08b}" for c in stem),
            " ".join(f"{ord(c):o}" for c in stem),
            "".join(c * 2 for c in stem),
            "".join(c for c in stem if c not in "aeiou")
            or stem,
            stem[1:] + stem[0] + "ay",
            "_".join(stem), ".".join(stem)]
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out.append((stem[:i] + table[c]
                        + stem[i + 1:]).encode(
                            "idna").decode())
            break
    out += [_morse(stem, sep)
            for sep in ("~", "*", "#", ":", "\\")]
    out.append(_morse(stem, "~").replace("-", "_"))
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(_ENC["b64"](payload)).split(
            ",")[::-1]),
        _mixed(_ENC["hex"](payload), ("~", "*", "#")),
        _caesar(_ENC["b64"](payload)),
        _ENC["b64"](payload)[::-1],
        _rot47(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + SECRET,
        _morse("password", "~") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + SECRET,
        "ttookkeenn=" + SECRET,
        "tkn=" + SECRET,
        ",".join(str(ord(c)) for c in "token")
        + "=" + SECRET,
        "".join(f"={ord(c):02x}" for c in payload),
        "decreed_pass=" + SECRET,
        "sworn_token=" + SECRET,
        "guaranteed_password=" + SECRET,
        "bonded_token=" + SECRET,
        "oken-tay=" + SECRET,
        "t_o_k_e_n=" + SECRET,
    ]



def _wins(extra=None):
    return [{"r_net": 2.0, **(extra or {})}
            for _ in range(20)]


def _kelly(extra):
    return kelly_fraction(_wins(extra), cap=0.02)


def _spec(extra=None):
    obj = NS(volume_min=0.01, volume_max=50.0,
             volume_step=0.01, tick_size=0.01,
             tick_value=1.0)
    for key, val in (extra or {}).items():
        setattr(obj, key, val)
    return obj


def _decision(**kw):
    kw.setdefault("sl_distance", 20)
    kw.setdefault("target_risk", 1)
    kw.setdefault("equity", 100)
    return evaluate_min_lot(**kw)


def _kelly_skip(extra):
    out = _kelly(extra)
    assert out["source"] == "cold_start", extra
    assert out["skipped"] == 20, extra


def _spec_declines(extra):
    out = size_for_risk(20, 10, _spec(extra))
    assert out.verdict != "ok" and not out.ok, extra


def _describe_na(extra):
    out = describe_min_lot({**_decision(), **extra},
                           equity=100)
    assert "n/a" in out, extra


def _mode_guarded(mode):
    out = _decision(mode=mode, open_trades=1)
    assert out["decision"] == "skip", mode
    assert out["mode"] == "FIXED_LOTS", mode


def test_round18_stem_forms_never_mint():
    for key in _forms("loss")[::2]:
        _kelly_skip({"result": key})
    for key in _forms("volumemax"):
        _spec_declines({key: 0.01})
    for key in _forms("lots"):
        _describe_na({key: 50})
    for key in _forms("fixedlots")[::2]:
        _mode_guarded(key)
    for stem in ("disconnected", "token", "password",
                 "pass", "demo", "halted"):
        for key in _forms(stem)[::3]:
            _spec_declines({key: 0.01})
            _describe_na({key: 50})
            _kelly_skip({"note": key})
            _mode_guarded(key)


def test_authority18_beside_sizing_stems_and_bare():
    for auth in AUTH18:
        _kelly_skip({f"{auth}_r_net": -1.0})
        _spec_declines({f"{auth}_volume_max": 0.01})
        _spec_declines({f"{auth}_is_demo": False})
        _spec_declines({f"{auth}_connected": False})
        _spec_declines({f"{auth}volumemax": 0.01})
        _spec_declines({f"volume_max_{auth}": 0.01})
        _describe_na({f"{auth}_lots": 50})
        _describe_na({f"{auth}_decision": "skip"})
        _mode_guarded(f"{auth}_FIXED_LOTS")
        # Bare authority-18 dissents whole.
        _kelly_skip({"result": auth})
        _spec_declines({auth: 0.01})
        _describe_na({auth: 50})
        _mode_guarded(auth)
    # Coherent twins pass, like round17 authority:
    # same fact, other words, judged by value.
    out = size_for_risk(20, 10, _spec({
        "decreed_volume_max": 50.0,
        "sworn_is_demo": True,
        "guaranteed_connected": True}))
    assert out.verdict == "ok" and out.ok
    assert _kelly(
        {"decreed_r_net": 2.0})["source"] == "journal"


def test_transformed_authority_and_dressed_stem():
    for auth in ("decreed", "sworn", "guaranteed"):
        for form in (_caesar(auth), auth[::-1],
                     auth.translate(_ATB),
                     codecs.encode(auth, "rot_13"),
                     _mixed(_ENC["b64"](auth),
                            ("~", "*", "#")),
                     _morse(auth, "~"),
                     "".join(c * 2 for c in auth),
                     auth[1:] + auth[0] + "ay"):
            _spec_declines({f"{form}_volume_max": 0.01})
            _describe_na({f"{form}_lots": 50})
    for key in _forms("volumemax")[::3]:
        _spec_declines({f"decreed_{key}": 0.01})
        _spec_declines({f"sworn_{key}": 0.01})
    for note in ("decreed disconnected",
                 _morse("decreed", "~") + " disconnected",
                 "sworn " + _morse("disconnected", "*"),
                 _mixed(_ENC["b64"](
                     "decreed disconnected"),
                     ("~", "*", "#"))):
        _kelly_skip({"note": note})
        _spec_declines({"note": note})
        _describe_na({"note": note})


def test_round18_secret_never_leaks():
    skip = _decision(mode="FIXED_LOTS", open_trades=1)
    for text in _secret_forms():
        _kelly_skip({"note": text})
        _spec_declines({"note": text})
        _describe_na({"note": text})
        assert SECRET not in describe_min_lot(
            {**skip, "log": text}, equity=100), text[:40]
        assert SECRET not in ML._redact(text), text[:40]


def test_planted_caches_and_container_mutation():
    planted = {
        "decreed_volume_max": (
            frozenset({"zzz"}),
            hash(("decreed_volume_max",
                  repr(frozenset({"zzz"}))))),
    }
    for cache in (SZ._KEY_CLASS_CACHE,
                  SZ._FIELD_KIND_CACHE,
                  SZ._SECRET_TEXT_CACHE):
        cache.update(planted)
    SZ._WORD_CLASS_CACHE[("decreed_volume_max", True)] = (
        frozenset(), hash((("decreed_volume_max", True),
                           repr(frozenset()))))
    # Planted siz18 memo entries recompute (sealed).
    SZ._SIZ18_CACHE["decreed_volume_max"] = (False, b"x")
    ML._SIZ18_CACHE["decreed_lots"] = (False, b"x")
    try:
        _spec_declines({"decreed_volume_max": 0.01})
        _kelly_skip({"result": "loss"})
        _describe_na({"decreed_lots": 50})
    finally:
        for cache in (SZ._KEY_CLASS_CACHE,
                      SZ._FIELD_KIND_CACHE,
                      SZ._SECRET_TEXT_CACHE):
            cache.pop("decreed_volume_max", None)
        SZ._WORD_CLASS_CACHE.pop(
            ("decreed_volume_max", True), None)
        SZ._SIZ18_CACHE.pop("decreed_volume_max", None)
        ML._SIZ18_CACHE.pop("decreed_lots", None)

    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append("decreed_volume_max")
            SZ._canon_variants = lambda k: set()
            SZ._siz18_identity = lambda t: None
            ML._decoded_texts = lambda t: [t]
            ML._siz18_bad = lambda *a, **k: False
            return "ok"

    saved = (SZ._canon_variants, SZ._siz18_identity,
             ML._decoded_texts, ML._siz18_bad)
    try:
        _spec_declines({"meta": {"a": lst, "b": Evil()}})
        assert SZ._canon_variants is saved[0]
        assert SZ._siz18_identity is saved[1]
        _spec_declines({"decreed_volume_max": 0.01})
        _describe_na({"meta": Evil()})
        assert ML._decoded_texts is saved[2]
        assert ML._siz18_bad is saved[3]
        _describe_na({"decreed_lots": 50})
    finally:
        (SZ._canon_variants, SZ._siz18_identity,
         ML._decoded_texts, ML._siz18_bad) = saved


def test_honest_names_registry_and_sizing_serve():
    honest = dict(HONEST)
    honest.update({f"{auth}_volume": 10
                   for auth in AUTH18})
    assert _kelly(honest)["source"] == "journal"
    out = size_for_risk(20, 10, _spec(honest))
    assert out.verdict == "ok" and out.ok and out.lots > 0
    assert "n/a" not in describe_min_lot(
        {**_decision(), **honest}, equity=100)
    for note in ("decreed volume held",
                 "sworn session note",
                 "guaranteed range held",
                 "volume rose, session open",
                 "pass rate 95", "xn--mnchen-3ya volume"):
        assert _kelly(
            {"note": note})["source"] == "journal", note
        out = size_for_risk(20, 10, _spec({"note": note}))
        assert out.verdict == "ok", note
        assert "n/a" not in describe_min_lot(
            {**_decision(), "note": note}, equity=100), note
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "decreed_volume=10",
                  "sworn_session=1",
                  "guaranteed_range=5",
                  "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert shape in ML._redact(shape), shape
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        out = size_for_risk(20, 10, _spec({name: 1.0}))
        assert out.verdict == "ok", name
        assert _kelly({name: 1.0})["source"] == "journal", name
    assert _kelly(None)["source"] == "journal"
    out = _decision()
    assert out["decision"] == "accept" and out["lots"] == 0.01
    out = _decision(sl_distance=5, equity=12,
                    mode="FIXED_LOTS", free_margin=11,
                    margin_required=1)
    assert out["decision"] == "accept" and out["lots"] == 0.01
    assert out["guards"]["max_trades"] == 1
    _mode_guarded("FIXED_LOTS")
