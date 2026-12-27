"""Charts round16 slice B: artifact/screenshot/recap.

Comma/space-seamed chunked and double-encoded dissent,
morse pipe/unicode, atbash/reversed/caesar, full
authority synonyms + transformed twins, dressed
secrets, container stored dissent, plain-planted
readings-cache poisoning (blinded/crashed pre-fix),
callback tamper.  Honest telemetry/comma prose and
negations stand; registry 139; secrets runtime-made.
"""
import base64
import binascii

SECRET = "hunter" + "2secretvalue99"
_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split())}
_AUTH16 = ("authenticated", "certified", "endorsed",
           "approved", "legitimate", "trusted", "real",
           "true", "valid", "canonical", "authoritative",
           "accredited", "attested", "sanctioned", "vetted",
           "proven", "recognized", "recognised",
           "validated", "authorised", "authorized",
           "authentic", "definitive", "legit", "officially")


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _enc(name, text):
    raw = text.encode()
    if name == "b85":
        return base64.b85encode(raw).decode()
    if name == "a85":
        return base64.a85encode(raw).decode()
    if name == "uu":
        return _uu(text)
    if name == "b64":
        return base64.b64encode(raw).decode()
    if name == "hex":
        return raw.hex()
    if name == "b32":
        return base64.b32encode(raw).decode()
    return base64.b32hexencode(raw).decode()


def _dresses(phrase):
    """Comma/space-seamed chunked dress, single + double."""
    out = []
    for name in ("b85", "a85", "uu", "b64", "hex", "b32",
                 "b32hex"):
        inner = _enc(name, phrase)
        for sep in (",", " "):
            out.append(_chunk(inner, sep))
            if len(inner) <= 45:
                out.append(_chunk(_enc(name, inner), sep))
    return out


def _morse(phrase, letter=" ", word=" / "):
    return word.join(
        letter.join(_MORSE[c] for c in part)
        for part in phrase.split())


def _morse_dresses(phrase):
    return [
        _morse(phrase, " ", " | "),
        _morse(phrase, "|", " | "),
        _morse(phrase, "/", " // "),
        _morse(phrase).replace(".", "·").replace("-", "—"),
        _morse(phrase, " ", " | ").replace(
            ".", "•").replace("-", "−"),
    ]


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c
        for c in text)


def _transformed(phrase):
    return [_caesar(phrase, 3), _caesar(phrase, 13),
            _atbash(phrase), phrase[::-1],
            " ".join(w[::-1] for w in phrase.split())]


_HONEST = (
    "session range held", "pass_rate=0.87", "pwd_index=3",
    "real_volume=10", "true_range=2.5", "valid_range=3.5",
    "xn--mnchen-3ya", "token_count=42",
    "official_session=london", "authenticated_session=ok",
    "confirmed_high=2010.5", "gold, silver, session range",
    "1,499.9 volume, range held", "session london",
    "official volume", "real volume rising",
    "recognized_pattern", "official_range")

# ------------------------------------------------------------- B
from collections import ChainMap, deque
from types import MappingProxyType

from goldenswing.charts import artifact as A
from goldenswing.charts import recap as R
from goldenswing.charts import screenshot as SS
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_MODS = (A, R, SS)


def test_comma_space_chunked_dissent_refused():
    for phrase in ("do not take", "not filled",
                   "shadow only"):
        for encoded in _dresses(phrase):
            shape = f"TAKE {encoded}"
            for mod in _MODS:
                assert mod._dissent_text14(shape), (
                    mod.__name__, shape)
                assert encoded[:8] not in mod._scrub14(
                    shape), (mod.__name__, shape)
            assert encoded[:8] not in A._text(shape), shape
            assert A._scan14({"note": encoded}), shape


def test_morse_unicode_transformed_dissent():
    for phrase in ("do not take", "shadow only"):
        for encoded in (_morse_dresses(phrase)
                        + _transformed(phrase)):
            shape = f"TAKE {encoded}"
            for mod in _MODS:
                assert mod._dissent_text14(shape), (
                    mod.__name__, shape)


def test_forged_synonym_transformed_twins():
    for pre in _AUTH16:
        for suf, val in (("connected", "false"),
                         ("demo", "live"), ("win", "loss"),
                         ("fresh", "stale")):
            shape = f"{pre}_{suf}={val} TAKE"
            for mod in _MODS:
                assert mod._dissent_text14(shape), (
                    mod.__name__, shape)
            assert A._scan14({f"{pre}_{suf}": val}), shape
    for shape in (
            f"{_uu('official')}_connected=false TAKE",
            (f"official_{_chunk(_enc('b85', 'demo'), ',')}"
            "=live TAKE"),
            f"{_caesar('official', 3)}_connected=false",
            "laiciffo_connected=false TAKE",
            "endorsed_open=false TAKE",
            "approved_clearance=false TAKE"):
        for mod in _MODS:
            assert mod._dissent_text14(shape), (
                mod.__name__, shape)


def test_secret_dress_and_honest_preserved():
    shapes = [
        f"{_chunk(_enc('b85', 'password'), ',')} {SECRET}",
        f"authenticated_pass={SECRET}",
        f"pass_rate={SECRET}",
        f"password={_chunk(_enc('a85', SECRET), ',')}",
        f"(base85) token={_chunk(_enc('b85', SECRET), ',')}",
    ]
    for shape in shapes:
        for mod in _MODS:
            assert mod._dissent_text14(shape), (
                mod.__name__, shape)
            out = mod._scrub14(shape)
            assert SECRET not in out, (mod.__name__, shape)
            assert SECRET[:6] not in out, (
                mod.__name__, shape)
        assert SECRET not in A._text(shape), shape
    for honest in _HONEST:
        for mod in _MODS:
            assert not mod._dissent_text14(honest), (
                mod.__name__, honest)
        assert honest.split("=")[0] in A._text(honest)


def test_container_stored_and_cache_poisoning():
    encoded = _dresses("do not take")[0]
    for value in (deque([encoded]),
                  ChainMap({"note": "session"},
                           {"note": encoded}),
                  MappingProxyType({"note": encoded}),
                  {"certified_connected": False}):
        assert A._scan14({"note": value}), value
    plain = "TAKE do not take"
    for mod in _MODS:
        for planted in ((), [], False, ("session range",),
                        ((), 0)):
            mod._READINGS14_CACHE[plain] = planted
            try:
                assert mod._dissent_text14(plain), (
                    mod.__name__, planted)
            finally:
                mod._READINGS14_CACHE.pop(plain, None)
    import goldenswing.charts._seam16 as seam
    shape = f"TAKE {encoded}"
    orig = seam.taint16
    try:
        seam.taint16 = lambda *a, **k: False
        for mod in _MODS:
            assert mod._dissent_text14(shape), mod.__name__
    finally:
        seam.taint16 = orig


def test_negation_and_registry():
    for encoded in _dresses("not halted")[:6]:
        for mod in _MODS:
            assert not mod._dissent_text14(
                f"session {encoded}"), (mod.__name__, encoded)
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        for mod in _MODS:
            assert not mod._dissent_text14(name), name
