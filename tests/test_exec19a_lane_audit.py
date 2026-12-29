"""Exec round19 slice A: placement/friction/validity.

Round19 births probed on 94132d48: authority-19 synonyms
mandated/commissioned/inaugurated/proclaimed/chartered/
credentialed/legitimized/legitimised/conclusive/
irrevocable/binding/sovereign/supreme/imperial/
consecrated/sanctified/empowered/designated/appointed/
declared/hallowed/exalted/entrusted/delegated beside a
stem in either order, camel/phrase/caesar/new-seam dress,
new seams (^%& +?@ !$^ quote/bullet/middot/en-em-dash,
bracket-wrapped chunks, alternating underscore-dash, tab)
around encoded bodies, keyboard-shift / progressive-
caesar / vigenere / xor dress, interleaved-junk /
transposition / suffix / repeat word dress, spelled-
letter and NATO spellings, morse dit/dah + 0/1 +
plus-equals code, base58 bodies and utf7/entity/roman
codepoint dress, and new-seam secret payload/label.
Honest pass_rate/pwd_index/token_count/official_volume/
mandated_volume/sovereign_range/binding_agent/
supreme_session/chartered_pattern/commissioned_envelope/
declared_volume/xn--mnchen-3ya/session/true_range and
the 139 registry names ride.  Fake credential value
only; scratch only.
"""
import base64
import binascii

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
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")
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
ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]
B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _caesar(s, sh=3):
    return "".join(
        chr((ord(c) - 97 + sh) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + sh) % 26 + 65)
        if c.isupper() else c for c in s)


def _kb(t, d=1):
    out = ""
    for c in t:
        done = c
        for row in ROWS:
            if c in row:
                i = row.index(c) + d
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(t):
    return "".join(_caesar(c, i + 1) if c.isalpha() else c
                   for i, c in enumerate(t))


def _vig(t, key="gold"):
    out, k = "", 0
    for c in t:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(w, sep=" "):
    return sep.join(_MORSE[c] for c in w)


def _ditdah(w):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in w)


def _morse01(w):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in w)


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out or "1"


def _utf7(w):
    return "+" + base64.b64encode(
        w.encode("utf-16-be")).decode().rstrip("=") + "-"


def _seam_forms(stem):
    out = []
    for enc in ENC.values():
        s = enc(stem)
        out += [_mixed(s, ("^", "%", "&")),
                _mixed(s, ("+", "?", "@")),
                _mixed(s, ("!", "$", "^")),
                _mixed(s, ("_", "-")),
                _mixed(s, ("-", "_", "."))]
    for enc in list(ENC.values())[:4]:
        s = enc(stem)
        out += [_mixed(s, ("'", '"', "`")),
                _chunk(s, "\u2022"), _chunk(s, "\u00b7"),
                _chunk(s, "\u2013"), _chunk(s, "\u2014", 3),
                _chunk(s, "\t")]
    b64 = ENC["b64"](stem)
    out += [
        "".join("[" + b64[i:i + 2] + "]"
                for i in range(0, len(b64), 2)),
        "".join("(" + ENC["hex"](stem)[i:i + 2] + ")"
                for i in range(0, len(ENC["hex"](stem)), 2)),
        "".join("{" + ENC["b32"](stem)[i:i + 2] + "}"
                for i in range(0, len(ENC["b32"](stem)), 2)),
        _chunk(b64, "<>"), _chunk(b64, "><", 3)]
    return out


def _dress_forms(stem):
    b64 = ENC["b64"](stem)
    return [
        _kb(stem), _kb(stem, -1),
        _kb("official_direction"),
        _kb("mandated_direction"),
        _prog(stem), _vig(stem), _vig(stem, "key"),
        _prog(b64), _vig(b64),
        bytes(b ^ 0x20 for b in stem.encode()).hex(),
        bytes(b ^ 0x55 for b in stem.encode()).hex(),
        base64.b64encode(
            bytes(b ^ 0x55 for b in stem.encode())).decode(),
        ",".join(b64[i:i + 2][::-1]
                 for i in range(0, len(b64), 2)),
        "x".join(stem), "h1a2l3t4e5d", "h0a0l0t0e0d",
        "haltde", stem[::-1], "mandated_haltde",
        "aitch_ay_el_tee_ee_dee",
        "hotel_alpha_lima_tango_echo_delta",
        _ditdah(stem), _morse01(stem),
        _morse(stem).replace(".", "+").replace("-", "="),
        _b58(stem), _b58("mandated_direction"),
        _utf7(stem),
        "".join("\\u{" + format(ord(c), "x") + "}"
                for c in stem),
        ",".join(f"0x{ord(c):02x}" for c in stem),
        "".join(f"%u{ord(c):04x}" for c in stem),
        stem + "wise", stem + "ish",
        stem + "_" + stem, "the_" + stem, "pre_" + stem,
        '{"mandated_direction": -1}',
        "sovereign direction=-1",
    ]


def _secret_forms():
    payload = f"token={VALUE}"
    return [
        _mixed(ENC["b64"](payload), ("^", "%", "&")),
        _mixed(ENC["b64"](payload), ("+", "?", "@")),
        _mixed(ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(ENC["b64"](payload)),
        _vig(ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + VALUE,
        _morse01("token") + "=" + VALUE,
        "tee_oh_kay_ee_en=" + VALUE,
        _kb("token") + "=" + VALUE,
        _mixed(ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + VALUE,
        "tokne=" + VALUE,
        "txoxkxexn=" + VALUE,
        "mandated_pass=" + VALUE,
        "sovereign_token=" + VALUE,
    ]


HONEST = ("pass_rate", "pwd_index", "token_count",
          "official_volume", "sealed_volume",
          "accepted_volume", "registered_agent",
          "decreed_volume", "sworn_session",
          "guaranteed_range", "xn--mnchen-3ya", "session",
          "true_range", "official_session",
          "actual_volume", "mandated_volume",
          "sovereign_range", "binding_agent",
          "supreme_session", "chartered_pattern",
          "commissioned_envelope", "declared_volume",
          "mandated volume rose on the session",
          "sovereign range note",
          "the binding agent held at support",
          "a,b,c,d e f")


def _assert_dissent(text):
    assert P._phrase_dissent(text), text
    assert F._dissent_text(text), text
    assert V.Evidence("structure", 1.0, text).detail \
        == "setup is dead", text


def test_authority19_synonyms_beside_stem_refused():
    for word in AUTH19:
        for stem in ("direction", "halted", "demo"):
            _assert_dissent(f"{word}_{stem}")
        _assert_dissent(f"direction_{word}")
        assert not P._phrase_dissent(f"{word}_volume")
        assert not F._dissent_text(f"{word}_volume")
        assert V.Evidence(
            "structure", 1.0,
            f"{word}_volume").detail == f"{word}_volume"
    for word in AUTH19[:8]:
        for text in (word + "Direction",
                     word + " direction",
                     _caesar(word) + "_direction",
                     word + "_" + _mixed(
                         ENC["b64"]("direction"),
                         ("^", "%", "&")),
                     _mixed(ENC["b64"](word),
                            ("^", "%", "&"))
                     + "_direction"):
            _assert_dissent(text)


def test_new_seams_and_brackets_refused():
    for text in _seam_forms("halted"):
        _assert_dissent(text)


def test_keyboard_spelled_and_codepoint_dress_refused():
    for text in _dress_forms("halted"):
        _assert_dissent(text)


def test_new_seam_secret_never_leaks():
    for text in _secret_forms():
        assert P._secret_dressed(text), text[:40]
        assert F._has_secret(text), text[:40]
        assert VALUE not in F._scrub_text(text), text[:40]
        assert VALUE not in V.Evidence(
            "structure", 1.0, text).detail, text[:40]


def test_planted_exe19_cache_recomputes():
    key = ("mandated_direction", False, False, True, False)
    for mod in (P, F, V):
        mod._EXE19_CACHE[key] = (False, b"planted")
        mod._EXE19_CACHE["pass_rate"] = (True, b"planted")
    _assert_dissent("mandated_direction")
    for mod in (P, F, V):
        assert mod._exe19_identity("pass_rate") is None


def test_honest_controls_invariants_and_139():
    for text in HONEST:
        assert not P._phrase_dissent(text), text
        assert not P._secret_dressed(text), text
        assert not F._dissent_text(text), text
        assert not F._has_secret(text), text
        if text not in ("pwd_index", "token_count"):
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
