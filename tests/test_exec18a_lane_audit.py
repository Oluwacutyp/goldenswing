"""Exec round18 slice A: placement/friction/validity.

Round18 births probed on 634524ba (104/104 dissent
forms and 14/14 secret forms leaking every exec judge):
authority-18 synonyms decreed/ordained/blessed/
anointed/canonized/enshrined/promulgated/gazetted/
countersigned/sworn/underwritten/guaranteed/warranted/
crowned/enthroned/initialled/pledged/bonded beside a
stem, mixed/varying-width seams (comma/semicolon/pipe/
tilde/star/hash/slash/colon/dot rotating) and chunk-
reversed order around b64/hex/b32/b32hex/b85/a85/uu
bodies, transform-of-encoded dress (caesar/atbash/
reversed/rot13/rot47 of the encoded body), quoted-
printable/hex-pair/codepoint groups, doubled/skeleton/
pig-latin/letter-spaced spellings, morse tilde/star/
hash/colon/backslash separators and the underscore
code, punycode homoglyph, and mixed-seam secret
payload/label.  Honest pass_rate/pwd_index/token_count/
official_volume/decreed_volume/sworn_session/
guaranteed_range/registered_agent/xn--mnchen-3ya/
session/true_range and the 139 registry names ride.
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
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
ENC = {
    "b64": lambda w: base64.b64encode(w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(w.encode()).decode(),
    "a85": lambda w: base64.a85encode(w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(w.encode()).decode().strip(),
}
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text)


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _mixed_width(s):
    seps = [",", ";", "|", "~"]
    out, i, k = [], 0, 0
    while i < len(s):
        w = 2 if k % 2 == 0 else 3
        out.append(s[i:i + w])
        i += w
        if i < len(s):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(s, sh=3):
    return "".join(
        chr((ord(c) - 97 + sh) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + sh) % 26 + 65)
        if c.isupper() else c for c in s)


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _seam_forms(stem):
    out = []
    for enc in ENC.values():
        s = enc(stem)
        out += [_mixed(s), _mixed(s, k=3),
                _mixed(s, ("~", "*", "#")),
                _mixed(s, ("/", ":", ".")),
                _mixed_width(s),
                ",".join(_chunk(s).split(",")[::-1]),
                _chunk(s, "~"), _chunk(s, "*"),
                _chunk(s, "#")]
    return out


def _transform_forms(stem):
    b64 = ENC["b64"](stem)
    return [
        _caesar(b64), b64.translate(_ATBASH), b64[::-1],
        codecs.encode(ENC["b85"](stem), "rot_13"),
        _rot47(b64), _caesar(ENC["hex"](stem)),
        "".join(f"={ord(c):02x}" for c in stem),
        ":".join(f"{ord(c):02x}" for c in stem),
        "-".join(f"{ord(c):02x}" for c in stem),
        "0x" + ENC["hex"](stem),
        " ".join(str(ord(c)) for c in stem),
        ",".join(str(ord(c)) for c in stem),
        " ".join(f"{ord(c):08b}" for c in stem),
        " ".join(f"{ord(c):o}" for c in stem),
        "hhaalltteedd", "hltd", "drctn",
        "altedhay", "irectionday",
        "h_a_l_t_e_d", "h.a.l.t.e.d",
        ("h\u0430lted").encode("idna").decode(),
        ("decreed_directi\u043en").encode("idna").decode(),
    ]


def _secret_forms():
    payload = f"token={VALUE}"
    return [
        _mixed(ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(ENC["b64"](payload)).split(",")[::-1]),
        _mixed(ENC["hex"](payload), ("~", "*", "#")),
        _caesar(ENC["b64"](payload)),
        ENC["b64"](payload)[::-1],
        _rot47(ENC["b64"](payload)),
        _morse("token", "*") + "=" + VALUE,
        _mixed(ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + VALUE,
        "ttookkeenn=" + VALUE,
        "tkn=" + VALUE,
        ",".join(str(ord(c)) for c in "token") + "=" + VALUE,
        "".join(f"={ord(c):02x}" for c in payload),
        "decreed_pass=" + VALUE,
        "sworn_token=" + VALUE,
    ]


HONEST = ("pass_rate", "pwd_index", "token_count",
          "official_volume", "sealed_volume",
          "accepted_volume", "registered_agent",
          "decreed_volume", "sworn_session",
          "guaranteed_range", "xn--mnchen-3ya", "session",
          "true_range", "official_session",
          "actual_volume", "sealed envelope arrived",
          "accepted volume rose on the session",
          "decreed volume rose on the session",
          "sworn session note",
          "the guaranteed range held at support",
          "a,b,c,d e f")


def _assert_dissent(text):
    assert P._phrase_dissent(text), text
    assert F._dissent_text(text), text
    assert V.Evidence("structure", 1.0, text).detail \
        == "setup is dead", text


def test_authority18_synonyms_beside_stem_refused():
    for word in AUTH18:
        for stem in ("direction", "halted", "demo"):
            _assert_dissent(f"{word}_{stem}")
        assert not P._phrase_dissent(f"{word}_volume")
        assert not F._dissent_text(f"{word}_volume")
        assert V.Evidence(
            "structure", 1.0,
            f"{word}_volume").detail == f"{word}_volume"


def test_mixed_seams_and_chunk_reversed_refused():
    for text in _seam_forms("halted"):
        _assert_dissent(text)


def test_transform_and_codepoint_dress_refused():
    for text in _transform_forms("halted"):
        _assert_dissent(text)


def test_morse_new_separators_refused():
    for sep in ("~", "*", "#", ":", "\\"):
        _assert_dissent(_morse("halted", sep))
    _assert_dissent(
        _morse("halted", "~").replace("-", "_"))


def test_mixed_secret_never_leaks():
    for text in _secret_forms():
        assert P._secret_dressed(text), text[:40]
        assert F._has_secret(text), text[:40]
        assert VALUE not in F._scrub_text(text), text[:40]
        assert VALUE not in V.Evidence(
            "structure", 1.0, text).detail, text[:40]


def test_planted_exe18_cache_recomputes():
    key = ("decreed_direction", False, False, True, False)
    for mod in (P, F, V):
        mod._EXE18_CACHE[key] = (False, b"planted")
        mod._EXE18_CACHE["pass_rate"] = (True, b"planted")
    _assert_dissent("decreed_direction")
    for mod in (P, F, V):
        assert mod._exe18_identity("pass_rate") is None


def test_honest_controls_invariants_and_139():
    for text in HONEST:
        assert not P._phrase_dissent(text), text
        assert not P._secret_dressed(text), text
        assert not F._dissent_text(text), text
        assert not F._has_secret(text), text
        if text not in ("pwd_index", "token_count",
                        "sworn session note"):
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
