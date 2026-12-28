"""Forecast round18 slice A: guard/outlook.

Mixed/varying seams (~*#/:. rotating, widths 2/3),
chunk-reversed order, transform-of-encoded dress
(caesar/atbash/reversed/rot13/rot47 of the encoded
body), quoted-printable / hex-pair / 0x / decimal-
binary-octal codepoint groups, doubled-letter /
vowel-skeleton / pig-latin / letter-spaced spellings,
morse tilde/star/hash/colon/backslash separators and
the underscore code, punycode homoglyph identity, and
authority synonyms (decreed/ordained/blessed/anointed/
canonized/enshrined/promulgated/gazetted/countersigned/
sworn/underwritten/guaranteed/warranted/crowned/
enthroned/initialled/pledged/bonded beside the round17
set) beside direction/live/bare/glued slots, dressed
authority beside a plain stem, secret label dress and
nested object/dict dissent.  Honest pass_rate/pwd_index/
token_count/true_range/sealed/decreed_volume/
registered_agent/sworn_session/guaranteed_range/
xn--mnchen-3ya/session_open and comma prose stand clean
and unchanged; agreeing authority twin stands and never
mints; registry 139, forecast gate blocked.  Secrets
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalnum())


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


_ENC = {"b64": lambda w: base64.b64encode(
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
            w.encode()).decode().strip()}


def _forms(stem):
    """Round18 dress, sampled every 3rd (judgment18
    shape): mixed/varying seams ~*#/:., chunk-reversed,
    transform-of-encoded, qp/hex-pair/0x/codepoint,
    doubled/skeleton/pig-latin/letter-spaced, morse
    ~*#:\\ + underscore, punycode homoglyph."""
    out = {}
    for name, enc in _ENC.items():
        blob = enc(stem)
        out[name + "-mixed"] = _mixed(blob)
        out[name + "-mixed3"] = _mixed(blob, width=3)
        out[name + "-mixed~*#"] = _mixed(
            blob, ("~", "*", "#"))
        out[name + "-mixed/:."] = _mixed(
            blob, ("/", ":", "."))
        out[name + "-width"] = _mixed_width(blob)
        out[name + "-chunkrev"] = ",".join(
            _chunk(blob).split(",")[::-1])
        for sep in "~*#":
            out[name + "-chunk" + sep] = _chunk(blob, sep)
    b64 = _ENC["b64"](stem)
    out["caesar-b64"] = _caesar(b64)
    out["atbash-b64"] = b64.translate(_ATBASH)
    out["rev-b64"] = b64[::-1]
    out["rot13-b85"] = codecs.encode(
        _ENC["b85"](stem), "rot_13")
    out["rot47-b64"] = _rot47(b64)
    out["caesar-hex"] = _caesar(_ENC["hex"](stem))
    out["qp"] = "".join(f"={ord(c):02x}" for c in stem)
    out["hexpair:"] = ":".join(
        f"{ord(c):02x}" for c in stem)
    out["hexpair-"] = "-".join(
        f"{ord(c):02x}" for c in stem)
    out["0xhex"] = "0x" + _ENC["hex"](stem)
    out["dec"] = " ".join(str(ord(c)) for c in stem)
    out["dec,"] = ",".join(str(ord(c)) for c in stem)
    out["bin"] = " ".join(f"{ord(c):08b}" for c in stem)
    out["oct"] = " ".join(f"{ord(c):o}" for c in stem)
    out["doubled"] = "".join(c * 2 for c in stem)
    out["skeleton"] = "".join(
        c for c in stem if c not in "aeiou") or stem
    out["piglatin"] = stem[1:] + stem[0] + "ay"
    out["letterspaced_"] = "_".join(stem)
    out["letterspaced."] = ".".join(stem)
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out["puny"] = (stem[:i] + table[c]
                           + stem[i + 1:]).encode(
                               "idna").decode()
            break
    for sep in ("~", "*", "#", ":", "\\"):
        out["morse" + sep] = _morse(stem, sep)
    out["morse-underscore"] = _morse(
        stem, "~").replace("-", "_")
    return [f for i, f in enumerate(out.values())
            if i % 3 == 0]


def _secrets():
    payload = f"pass={_SEC}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(_chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + _SEC)
    for auth in _AUTH18:
        out.append(f"{auth}_pass={_SEC}")
    return out


_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "true_range", "real_volume", "official_volume",
    "sealed_volume", "registered_agent", "decreed_volume",
    "sworn_session", "guaranteed_range", "xn--mnchen-3ya",
    "session_open", "volume rose, session open",
    "sealed volume held, registered agent note",
    "decreed volume held", "sworn session note")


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


def test_round18_down_forms_refused():
    forms = _forms(_j("do", "wn"))
    assert len(forms) >= 30
    for note in forms:
        assert _dir({"note": note}) is None, note
        assert "down" in gd.decoded_forms16(note), note
    assert gd.forged_dissent15("decreed_direction", -1)
    assert not gd.forged_dissent15("decreed_direction", 1)
    assert "direction" in gd.key_readings16(
        "decreed_direction")


def test_authority18_slots_agreeing_stands():
    for word in _AUTH18:
        assert _dir({f"{word}_direction": -1}) is None, word
        assert _dir({f"{word}direction": -1}) is None, word
        assert _dir({f"{word}_live": False}) is None, word
        assert _dir({word: False}) is None, word
        # Agreeing twin stands, never mints; honest
        # telemetry beside the same synonym stands.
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
    for form in _forms("decreed"):
        assert _dir({f"{form}_direction": -1}) is None, form

    class Nested:
        pass

    obj = Nested()
    obj.decreed_direction = -1
    assert _dir({"meta": obj}) is None
    assert _dir({"meta": {"decreed_direction": -1}}) is None
    assert _dir({"meta": {"inner": {
        "sworn_decision": "reject"}}}) is None
    assert _dir({"meta": [obj]}) is None
    honest = {"decreed_volume": 3, "sworn_session": "x",
              "guaranteed_range": 2}
    assert _dir({"meta": honest}) == "UP"
    honest_obj = Nested()
    honest_obj.decreed_volume = 3
    honest_obj.sworn_session = "x"
    assert _dir({"meta": honest_obj}) == "UP"


def test_secret_forms_clean_and_refused():
    for note in _secrets():
        cleaned = O._clean_text("note " + note + " end", 400)
        assert _SEC not in cleaned, note
        assert _dir({"note": note}) is None, note
        assert gd.secret_statement16(note), note


def test_planted_fc18_cache_recomputes():
    saved = dict(gd._FC18_CACHE)
    try:
        # Copied-under-other-key and plain planted entries
        # recompute, never hide the twin.
        gd._FC18_CACHE["decreed_direction"] = \
            gd._fc18_seal_entry("other_key", "")
        assert gd._fc18_identity(
            "decreed_direction") == "direction"
        gd._FC18_CACHE["decreed_direction"] = ("", "planted")
        assert gd._fc18_identity(
            "decreed_direction") == "direction"
        assert gd._fc18_identity("decreed_volume") is None
    finally:
        gd._FC18_CACHE.clear()
        gd._FC18_CACHE.update(saved)


def test_pin_vocab_restores_fc18_judges():
    pin = O._pin_vocab16()
    try:
        O._fc18_bad = lambda *a, **k: False
        O._fc18_identity = lambda text: None
    finally:
        O._restore_vocab16(pin)
    assert O._fc18_identity("decreed_direction") == \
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
        assert gd._fc18_identity(name) is None, name
    gate = G.evaluate_gates(system="sys")
    assert gate["live_allowed"] is False
    assert not gate.get("live_vote")
    assert G.live_use_decision(gate) == "blocked"
