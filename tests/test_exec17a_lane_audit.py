"""Exec round17 slice A: placement/friction/validity.

Round17 births probed on 77f1abd: comma/mixed-seam
chunked encodings (b85/a85/uu/b64/hex/b32), morse
broken-bar/fullwidth separators, authority synonyms
accepted/ratified/licensed/registered/notarized/
witnessed/sealed/stamped beside a stem/identity,
chunked/double secret payload+label, punycode
homoglyph identity, planted validity secret cache.
Semi/pipe/double already read in placement/friction.
Honest pass_rate/pwd_index/token_count/official_volume/
sealed_volume/registered_agent/xn--mnchen-3ya/session/
true_range and all 139 names ride; friction 0.10
passes, a hair above refuses with the setup alive.
Fake credential value only; scratch only.
"""
import base64
import binascii
import codecs

import goldenswing.execution.friction_gate as F
import goldenswing.execution.placement as P
import goldenswing.execution.validity as V
from goldenswing.execution.friction_gate import (
    assess_entry_friction,
)
from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES,
)
from goldenswing.execution.placement import friction_verdict

VALUE = "zx9q-4815-wobble"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _mixed(blob),
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ","),
                blob[:3] + "," + blob[3:7] + ","
                + blob[7:]]
    uu = binascii.b2a_uu(stem.encode()).decode().strip()
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu)]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"),
            _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    return out


def _assert_dissent(text):
    assert P._phrase_dissent(text), text
    assert F._dissent_text(text), text
    assert V.Evidence("structure", 1.0, text).detail \
        == "setup is dead", text


def test_chunk_seams_and_double_refused():
    for stem in ("shadowonly", "setupisdead"):
        for text in _forms(stem):
            _assert_dissent(text)


def test_morse_bar_and_transform_labels_refused():
    for stem in ("shadowonly", "setupisdead",
                 "halttrading"):
        for sep in ("¦", "｜", "¦ ", " ｜ "):
            _assert_dissent(_morse(stem, sep))
        for text in (_caesar(stem, 1), _caesar(stem, 25),
                     stem.translate(_ATBASH), stem[::-1],
                     codecs.encode(stem, "rot_13")):
            _assert_dissent(text)


def test_authority_synonyms_beside_stem_refused():
    for word in SYNONYMS:
        for key in (f"{word}_xauusd", f"{word} xauusd",
                    f"{word}xauusd", f"{word}_demo",
                    f"{word}_order", f"xauusd_{word}",
                    f"{word}_halted", f"{word}_live",
                    f"{word}_eligible", f"{word}_direction",
                    f"{word}_entry", f"{word}_pass"):
            _assert_dissent(key)
        for key in (codecs.encode(word, "rot_13")
                    + "_xauusd",
                    word[::-1] + "_xauusd",
                    _caesar(word, 1) + "_xauusd",
                    word.translate(_ATBASH) + "_xauusd",
                    f"{word}_" + codecs.encode(
                        "xauusd", "rot_13"),
                    f"{word}_" + base64.b85encode(
                        b"xauusd").decode(),
                    f"{word}_" + _chunk(
                        base64.b85encode(
                            b"xauusd").decode(), ",")):
            _assert_dissent(key)
        assert not P._phrase_dissent(f"{word}_volume")
        assert not F._dissent_text(f"{word}_volume")
        assert V.Evidence(
            "structure", 1.0,
            f"{word}_volume").detail == f"{word}_volume"


def test_chunked_double_secret_never_leaks():
    payload = f"pass={VALUE}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(
            payload.encode()).decode(), ";"),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
        _chunk(base64.b64encode(b"pass").decode(), ";")
        + "=" + VALUE,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + VALUE,
        _morse("pass", "¦") + "=" + VALUE,
        _morse("password", "｜") + "=" + VALUE,
        "sealed_pass=" + VALUE,
        "accepted_password=" + VALUE,
        _caesar("password", 1) + "=" + VALUE,
    ]
    for text in forms:
        assert P._secret_dressed(text), text[:40]
        assert F._has_secret(text), text[:40]
        assert VALUE not in F._scrub_text(text), text[:40]
        assert VALUE not in V.Evidence(
            "structure", 1.0, text).detail, text[:40]


def test_punycode_homoglyph_identity_refused():
    for forged in ("sh\u0430dowonly",
                   "offici\u0430lxauusd",
                   "se\u0430led_xauusd"):
        key = forged.encode("idna").decode()
        assert key.startswith("xn--"), key
        _assert_dissent(key)
        _assert_dissent(key + "_xauusd")


def test_planted_validity_secret_cache_recomputes():
    text = "sealed_pass=" + VALUE
    V._SECRET_FREE_CACHE[text] = True
    try:
        assert VALUE not in V.Evidence(
            "structure", 1.0, text).detail
    finally:
        V._SECRET_FREE_CACHE.pop(text, None)
    honest = "sealed volume held"
    V._SECRET_FREE_CACHE[honest] = False
    try:
        assert V.Evidence(
            "structure", 1.0, honest).detail == honest
    finally:
        V._SECRET_FREE_CACHE.pop(honest, None)


def test_honest_controls_invariants_and_139():
    for text in ("pass_rate", "pwd_index", "token_count",
                 "official_volume", "sealed_volume",
                 "accepted_volume", "registered_agent",
                 "licensed_volume", "stamped_envelope",
                 "session", "true_range",
                 "xn--mnchen-3ya", "official_session",
                 "actual_volume",
                 "sealed envelope arrived",
                 "accepted volume rose on the session",
                 "registered agent note",
                 "the sealed range held at support",
                 "pass rate rose", "a,b,c,d e f"):
        assert not P._phrase_dissent(text), text
        assert not P._secret_dressed(text), text
        assert not F._dissent_text(text), text
        assert not F._has_secret(text), text
        if text not in ("pwd_index", "token_count"):
            assert V.Evidence(
                "structure", 1.0, text).detail == text
    for text in ("pass_rate=0.87",):
        assert V.Evidence(
            "structure", 1.0, text).detail == text
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(
        spread=1.000001, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    a = assess_entry_friction(
        entry=2000.0, stop=1990.0, spread_price=1.0)
    assert not a.refused and a.ratio == 0.10
    assert assess_entry_friction(
        entry=2000.0, stop=1990.0,
        spread_price=1.000001).refused
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not P._phrase_dissent(name), name
        assert not F._dissent_text(name), name
