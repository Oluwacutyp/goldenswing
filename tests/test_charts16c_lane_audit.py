"""Charts round16 slice C: tv/safe_json/desk_web/signal_web/reader/study/evidence/terminal.

Comma/space-seamed chunked + double dissent, morse
pipe/unicode, atbash/reversed/caesar, full authority
synonyms + transformed twins, dressed secrets,
container stored dissent, sealed-cache poisoning and
callback tamper past web16/charts15.  Honest
telemetry/comma prose/negations stand; registry 139,
demo-only/forecast/mirror invariants untouched.
Secrets runtime-assembled only.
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

# ------------------------------------------------------------- C
from collections import ChainMap, deque
from types import MappingProxyType

from goldenswing.charts import desk_web as DW
from goldenswing.charts import evidence_surface as EV
from goldenswing.charts import reader_page as RP
from goldenswing.charts import safe_json as SJ
from goldenswing.charts import signal_web as SW
from goldenswing.charts import study_page as SP
from goldenswing.charts import terminal_server as TS
from goldenswing.charts import tv_page as TV
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES


def _bool_outs(shape):
    return (SJ.dissent15_text(shape), TV._dissent16_text(shape),
            DW._dissent15(shape), SW._dissent15(shape),
            EV._dressed_dissent13(shape),
            TS._phrase_dissent(shape))


def _scrub_outs(shape):
    return tuple(str(out or "") for out in (
        SJ.scrub15_text(shape), TV._scrub16(shape),
        RP._scrub16(shape), SP._scrub16(shape),
        EV._text(shape), TS._clean_text(shape, 512),
        SJ.redact_secret_text(shape)))


def test_comma_space_chunked_dissent_everywhere():
    for phrase in ("do not take", "not filled",
                   "shadow only"):
        for encoded in _dresses(phrase):
            shape = f"TAKE {encoded}"
            assert all(_bool_outs(shape)), shape
            for out in _scrub_outs(shape):
                assert encoded[:8] not in out, (shape, out)
            assert SJ.container15_dissent(
                {"note": encoded}), shape
            assert TS._value_dissent(
                {"note": encoded}), shape


def test_morse_unicode_transformed_dissent():
    for phrase in ("do not take", "shadow only"):
        for encoded in (_morse_dresses(phrase)
                        + _transformed(phrase)):
            shape = f"TAKE {encoded}"
            assert SJ.dissent15_text(shape), shape
            assert TV._dissent16_text(shape), shape
            assert EV._dressed_dissent13(shape), shape
            assert TS._phrase_dissent(shape), shape
            for out in _scrub_outs(shape):
                assert encoded[:8] not in out, (shape, out)


def test_forged_synonym_transformed_twins():
    for pre in _AUTH16:
        for suf, val in (("connected", "false"),
                         ("demo", "live"), ("win", "loss"),
                         ("fresh", "stale")):
            shape = f"{pre}_{suf}={val} TAKE"
            assert SJ.dissent15_text(shape), shape
            assert TV._dissent16_text(shape), shape
            assert EV._dressed_dissent13(shape), shape
            assert TS._phrase_dissent(shape), shape
            for out in _scrub_outs(shape):
                assert pre not in out, (shape, out)
    for shape in (
            f"{_uu('official')}_connected=false TAKE",
            (f"official_{_chunk(_enc('b85', 'demo'), ',')}"
            "=live TAKE"),
            f"{_caesar('official', 3)}_connected=false",
            "laiciffo_connected=false TAKE",
            "endorsed_open=false TAKE",
            "approved_clearance=false TAKE"):
        assert SJ.dissent15_text(shape), shape
        assert TV._dissent16_text(shape), shape
        assert TS._phrase_dissent(shape), shape


def test_secret_dress_and_honest_preserved():
    shapes = [
        f"{_chunk(_enc('b85', 'password'), ',')} {SECRET}",
        f"authenticated_pass={SECRET}",
        f"pass_rate={SECRET}",
        f"password={_chunk(_enc('a85', SECRET), ',')}",
        f"(base85) token={_chunk(_enc('b85', SECRET), ',')}",
    ]
    for shape in shapes:
        for out in _scrub_outs(shape):
            assert SECRET not in out, (shape, out)
            assert SECRET[:6] not in out, (shape, out)
        assert SJ.dissent15_text(shape), shape
    for honest in _HONEST:
        assert not SJ.dissent15_text(honest), honest
        assert not TV._dissent16_text(honest), honest
        assert not EV._dressed_dissent13(honest), honest
        assert not TS._phrase_dissent(honest), honest
        assert honest.split("=")[0] in SJ.scrub15_text(
            honest), honest


def test_container_cache_callback_tamper():
    encoded = _dresses("do not take")[0]
    for value in (deque([encoded]),
                  ChainMap({"note": "session"},
                           {"note": encoded}),
                  MappingProxyType({"note": encoded})):
        assert SJ.container15_dissent({"note": value}), value
        assert TS._value_dissent({"note": value}), value
    import goldenswing.charts._seam16 as seam
    shape = f"TAKE {encoded}"
    orig = seam.taint16
    try:
        seam.taint16 = lambda *a, **k: False
        assert all(_bool_outs(shape)), shape
    finally:
        seam.taint16 = orig
    seam._CACHE16[shape] = (False, False, False, False)
    try:
        assert SJ.dissent15_text(shape), shape
    finally:
        seam._CACHE16.pop(shape, None)


def test_negation_registry_invariants():
    for encoded in _dresses("not halted")[:6]:
        assert not SJ.dissent15_text(
            f"session {encoded}"), encoded
        assert not TV._dissent16_text(
            f"session {encoded}"), encoded
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not SJ.dissent15_text(name), name
        assert name in SJ.scrub15_text(name), name
