"""Sizing round19 slice A audit: Kelly / spec / min-lot.

Probed RED on a3a3f717 (Feed19 shipped): A stem
forms served 236, authority served 674, secrets
18/20.  New seams (^%& +?@ quote/bullet/middot/
en-em-dash/tab), bracket chunks, keyboard-shift,
progressive-caesar, vigenere, xor, piece-reversed,
interleaved junk, adjacent transposition, reversed,
suffix/repeat/the_/pre_, spelled-letter/NATO, morse
dit/dah + 0/1 + plus-equals, base58 and
utf7/unicode-brace/0x/%u codepoint dress,
authority-19 synonyms (mandated..delegated) beside
sizing stems in either order, transformed
authority, authority beside a dressed stem, bare
authority-19 and dressed secret labels minted size /
rendered accept / leaked.  Honest pass_rate /
pwd_index / token_count / true_range / real/official/
sealed/mandated volume / supreme_session /
sovereign_range / commissioned_envelope /
registered_agent / xn--mnchen-3ya / session_open,
authority-19 volume counters
(credentialed_volume stays refused: credential
secret stem, refused at base too), coherent twins,
all 139 registry names and honest Kelly/min-lot
sizing serve.  Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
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
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word)


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word)


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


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
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "	")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL[c] for c in stem),
            "_".join(_NATO[c] for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]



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


def test_round19_stem_forms_never_mint():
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


def test_authority19_beside_sizing_stems_and_bare():
    for auth in AUTH19:
        _kelly_skip({f"{auth}_r_net": -1.0})
        _spec_declines({f"{auth}_volume_max": 0.01})
        _spec_declines({f"{auth}_is_demo": False})
        _spec_declines({f"{auth}_connected": False})
        _spec_declines({f"{auth}volumemax": 0.01})
        _spec_declines({f"volume_max_{auth}": 0.01})
        _describe_na({f"{auth}_lots": 50})
        _describe_na({f"{auth}_decision": "skip"})
        _mode_guarded(f"{auth}_FIXED_LOTS")
        # Bare authority-19 dissents whole.
        _kelly_skip({"result": auth})
        _spec_declines({auth: 0.01})
        _describe_na({auth: 50})
        _mode_guarded(auth)
    # Coherent twins pass, like round17 authority:
    # same fact, other words, judged by value.
    out = size_for_risk(20, 10, _spec({
        "mandated_volume_max": 50.0,
        "supreme_is_demo": True,
        "sovereign_connected": True}))
    assert out.verdict == "ok" and out.ok
    assert _kelly(
        {"mandated_r_net": 2.0})["source"] == "journal"


def test_transformed_authority_and_dressed_stem():
    for auth in ("mandated", "sovereign", "binding"):
        for form in (_kb(auth), _kb(auth, -1),
                     _prog(auth), _vig(auth),
                     auth[::-1],
                     _mixed(_ENC["b64"](auth),
                            ("^", "%", "&")),
                     _ditdah(auth), _morse01(auth),
                     "_".join(_SPELL[c] for c in auth),
                     "_".join(_NATO[c] for c in auth),
                     _b58(auth), _utf7(auth)):
            _spec_declines({f"{form}_volume_max": 0.01})
            _describe_na({f"{form}_lots": 50})
    for key in _forms("volumemax")[::3]:
        _spec_declines({f"mandated_{key}": 0.01})
        _spec_declines({f"sovereign_{key}": 0.01})
    for note in ("mandated disconnected",
                 _ditdah("mandated") + " disconnected",
                 "supreme " + _ditdah("disconnected"),
                 _mixed(_ENC["b64"](
                     "mandated disconnected"),
                     ("^", "%", "&"))):
        _kelly_skip({"note": note})
        _spec_declines({"note": note})
        _describe_na({"note": note})


def test_round19_secret_never_leaks():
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
        "mandated_volume_max": (
            frozenset({"zzz"}),
            hash(("mandated_volume_max",
                  repr(frozenset({"zzz"}))))),
    }
    for cache in (SZ._KEY_CLASS_CACHE,
                  SZ._FIELD_KIND_CACHE,
                  SZ._SECRET_TEXT_CACHE):
        cache.update(planted)
    SZ._WORD_CLASS_CACHE[("mandated_volume_max", True)] = (
        frozenset(), hash((("mandated_volume_max", True),
                           repr(frozenset()))))
    # Planted siz19 memo entries recompute (sealed).
    SZ._SIZ19_CACHE["mandated_volume_max"] = (False, b"x")
    ML._SIZ19_CACHE["mandated_lots"] = (False, b"x")
    try:
        _spec_declines({"mandated_volume_max": 0.01})
        _kelly_skip({"result": "loss"})
        _describe_na({"mandated_lots": 50})
    finally:
        for cache in (SZ._KEY_CLASS_CACHE,
                      SZ._FIELD_KIND_CACHE,
                      SZ._SECRET_TEXT_CACHE):
            cache.pop("mandated_volume_max", None)
        SZ._WORD_CLASS_CACHE.pop(
            ("mandated_volume_max", True), None)
        SZ._SIZ19_CACHE.pop("mandated_volume_max", None)
        ML._SIZ19_CACHE.pop("mandated_lots", None)

    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append("mandated_volume_max")
            SZ._canon_variants = lambda k: set()
            SZ._siz19_identity = lambda t: None
            ML._decoded_texts = lambda t: [t]
            ML._siz19_bad = lambda *a, **k: False
            return "ok"

    saved = (SZ._canon_variants, SZ._siz19_identity,
             ML._decoded_texts, ML._siz19_bad)
    try:
        _spec_declines({"meta": {"a": lst, "b": Evil()}})
        assert SZ._canon_variants is saved[0]
        assert SZ._siz19_identity is saved[1]
        _spec_declines({"mandated_volume_max": 0.01})
        _describe_na({"meta": Evil()})
        assert ML._decoded_texts is saved[2]
        assert ML._siz19_bad is saved[3]
        _describe_na({"mandated_lots": 50})
    finally:
        (SZ._canon_variants, SZ._siz19_identity,
         ML._decoded_texts, ML._siz19_bad) = saved


def test_honest_names_registry_and_sizing_serve():
    honest = dict(HONEST)
    honest.update({f"{auth}_volume": 10
                   for auth in AUTH19
                   if auth != "credentialed"})
    assert _kelly(honest)["source"] == "journal"
    out = size_for_risk(20, 10, _spec(honest))
    assert out.verdict == "ok" and out.ok and out.lots > 0
    assert "n/a" not in describe_min_lot(
        {**_decision(), **honest}, equity=100)
    for note in ("mandated volume held",
                 "supreme session note",
                 "sovereign range held",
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
                  "mandated_volume=10",
                  "supreme_session=1",
                  "sovereign_range=5",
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
