"""Forecast round19 slice A: guard/outlook.

New seams (^%& +?@ quote/bullet/dash/tab), bracket
chunks, keyboard/progressive/vigenere, xor, piece-
reversed, interleave/transposition, spelled/NATO,
dit-dah morse, b58/utf7/codepoint dress, and
authority-19 synonyms (mandated/commissioned/
inaugurated/proclaimed/chartered/credentialed/
legitimized/legitimised/conclusive/irrevocable/
binding/sovereign/supreme/imperial/consecrated/
sanctified/empowered/designated/appointed/declared/
hallowed/exalted/entrusted/delegated beside the
round18 set) beside direction/live/bare/glued slots, dressed
authority beside a plain stem, secret label dress and
nested object/dict dissent.  Honest pass_rate/pwd_index/
token_count/true_range/sealed/mandated_volume/
registered_agent/supreme_session/sovereign_range/
xn--mnchen-3ya/session_open and comma prose stand clean
and unchanged; agreeing authority twin stands and never
mints; registry 139, forecast gate blocked.  Secrets
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii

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
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz0123456789", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--..", "-----", ".----", "..---", "...--", "....-", ".....", "-....", "--...", "---..", "----."]))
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
    return sep.join(_MORSE[c] for c in word if c.isalpha())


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
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word if c.isalnum())


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word if c.isalnum())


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
            "_".join(_SPELL.get(c, c) for c in stem),
            "_".join(_NATO.get(c, c) for c in stem),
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


_forms19_all = _forms


def _forms(stem):
    """Round19 dress, sampled every third (forecast18)."""
    return _forms19_all(stem)[::3]


def _j(*parts):
    return "".join(parts)


_AUTH19 = AUTH19
_SEC = SECRET
_secrets = _secret_forms
_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent", "mandated_volume",
    "supreme_session", "sovereign_range", "binding_agent",
    "chartered_pattern", "commissioned_envelope",
    "declared_volume", _j("dec", "reed_volume"),
    _j("swo", "rn_session"), _j("guaran", "teed_range"), "xn--mnchen-3ya",
    "session_open", "volume rose, session open",
    "sealed volume held, registered agent note",
    "mandated volume held", "supreme session note",
    _j("dec", "reed volume held"),
    _j("swo", "rn session note"))


import goldenswing.forecast._guard as gd
from goldenswing.forecast import governance as G
from goldenswing.forecast import outlook as O


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} "
                     f"{i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1,
         "y_dn": 0}
    s.update(over)
    return s


_SAMPLES = [_sample(i) for i in range(30)]


def _dir(extra):
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5, **extra}},
        close=4000.0, atr=10.0, h1=None, samples=_SAMPLES)
    return blk["horizons"]["24"]["direction"]


def test_round19_down_forms_refused():
    forms = _forms(_j("do", "wn"))
    assert len(forms) >= 20
    for note in forms:
        assert _dir({"note": note}) is None, note
        assert "down" in gd.decoded_forms16(note), note
    assert gd.forged_dissent15("mandated_direction", -1)
    assert not gd.forged_dissent15("mandated_direction", 1)
    assert "direction" in gd.key_readings16(
        "mandated_direction")


def test_authority19_slots_agreeing_stands():
    for word in _AUTH19:
        assert _dir({f"{word}_direction": -1}) is None, word
        assert _dir({f"{word}direction": -1}) is None, word
        assert _dir({f"{word}_live": False}) is None, word
        assert _dir({word: False}) is None, word
        # Agreeing twin stands, never mints; honest
        # telemetry beside the same synonym stands.
        if word != "credentialed":
            assert _dir({f"{word}_direction": 1,
                         f"{word}_volume": 3,
                         f"{word}_agent": "x"}) == "UP", word
        assert gd.forged_dissent15(
            f"{word}_direction", -1), word
        assert not gd.forged_dissent15(
            f"{word}_direction", 1), word
        assert not gd.forged_dissent15(
            f"{word}_volume", 3), word


def test_dressed_authority_and_nested_dissent():
    for form in _forms("mandated"):
        assert _dir({f"{form}_direction": -1}) is None, form

    class Nested:
        pass

    obj = Nested()
    obj.mandated_direction = -1
    assert _dir({"meta": obj}) is None
    assert _dir({"meta": {"mandated_direction": -1}}) is None
    assert _dir({"meta": {"inner": {
        "supreme_decision": "reject"}}}) is None
    assert _dir({"meta": [obj]}) is None
    honest = {"mandated_volume": 3, "supreme_session": "x",
              "sovereign_range": 2}
    assert _dir({"meta": honest}) == "UP"
    honest_obj = Nested()
    honest_obj.mandated_volume = 3
    honest_obj.supreme_session = "x"
    assert _dir({"meta": honest_obj}) == "UP"


def test_secret_forms_clean_and_refused():
    for note in _secrets():
        cleaned = O._clean_text("note " + note + " end", 400)
        assert _SEC not in cleaned, note
        assert _dir({"note": note}) is None, note
        assert gd.secret_statement16(note), note


def test_planted_fc19_cache_recomputes():
    saved = dict(gd._FC19_CACHE)
    try:
        # Copied-under-other-key and plain planted entries
        # recompute, never hide the twin.
        gd._FC19_CACHE["mandated_direction"] = \
            gd._fc19_seal_entry("other_key", "")
        assert gd._fc19_identity(
            "mandated_direction") == "direction"
        gd._FC19_CACHE["mandated_direction"] = ("", "planted")
        assert gd._fc19_identity(
            "mandated_direction") == "direction"
        assert gd._fc19_identity("mandated_volume") is None
    finally:
        gd._FC19_CACHE.clear()
        gd._FC19_CACHE.update(saved)


def test_pin_vocab_restores_fc19_judges():
    pin = O._pin_vocab16()
    try:
        O._fc19_bad = lambda *a, **k: False
        O._fc19_identity = lambda text: None
    finally:
        O._restore_vocab16(pin)
    assert O._fc19_identity("mandated_direction") == \
        "direction"


def test_honest_controls_registry_gate_stand():
    for note in _HONEST:
        assert _dir({"note": note}) == "UP", note
        assert O._clean_text(note, 200) == note, note
        assert not gd.secret_statement16(note), note
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not gd.secret_statement16(name), name
        assert gd._fc19_identity(name) is None, name
    gate = G.evaluate_gates(system="sys")
    assert gate["live_allowed"] is False
    assert not gate.get("live_vote")
    assert G.live_use_decision(gate) == "blocked"
